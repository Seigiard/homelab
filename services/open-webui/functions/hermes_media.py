"""
title: Hermes media
author: homelab
description: Shows images and files that Hermes Agent generates (MEDIA:/opt/data/... paths) in Open WebUI chats. Each file is stored in Open WebUI for the person chatting and the path becomes an inline image or a download link.
version: 1.2.0
license: MIT
requirements:
"""

# Adapted from Hermify's "Hermify files" filter (https://github.com/omar2535/Hermify,
# openwebui/hermify_files.py, MIT). Hermify fetches files over HTTP from a server in the
# agent's container; here the agent's media directories are mounted read-only into Open
# WebUI instead (services/open-webui/docker-compose.yml):
#
#   /opt/data/cache/generated/...                  -> /hermes-media/default/...
#   /opt/data/profiles/<name>/cache/generated/...  -> /hermes-media/<name>/...
#
# Why it exists: Hermes's API server turns MEDIA: tags into images only in non-streaming
# replies (NousResearch/hermes-agent#94177, fix pending in PR #103239). The outlet runs on
# the finished reply, so streaming stays on.
#
# A chat may only use the media of its own Hermes profile: the profile comes from the
# connection URL of the model (/v1 -> default, /p/<name>/v1 -> <name>), never from the path
# the agent wrote. The outlet body comes from the browser, so the filter also checks that
# Open WebUI's own access control lets this user use the model; otherwise a person could
# name another person's model and file path and receive that file.
#
# Install: Admin Panel -> Functions -> + (New Function), paste this file, Save, switch it on
# and make it Global.

import logging
import mimetypes
import os
import re
import urllib.parse
from typing import Any, Optional

from pydantic import BaseModel, Field

log = logging.getLogger(__name__)

HERMES_HOME = "/opt/data"
MEDIA_SUBDIR = "cache/generated"
IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}


class Filter:
    class Valves(BaseModel):
        priority: int = Field(default=0, description="Filter order (lower runs first).")
        hermes_host: str = Field(
            default="hermes", description="Host name of the Hermes API server in connection URLs."
        )
        media_root: str = Field(
            default="/hermes-media", description="Where the profiles' media directories are mounted."
        )
        max_bytes: int = Field(default=50 * 1024 * 1024, description="Skip files larger than this.")
        max_files: int = Field(default=8, description="Most files attached per reply.")

    def __init__(self):
        self.valves = self.Valves()

    # -- helpers ---------------------------------------------------------------------

    async def _profile(self, model: Optional[dict], request) -> tuple[Optional[str], Optional[dict]]:
        """(Hermes profile, the model whose connection decided it), or (None, None).

        For a workspace model built on a Hermes model, the second item is the base model;
        the caller checks access to both."""
        if not model:
            return None, None
        if "urlIdx" not in model:
            # A workspace model built on top of a Hermes model.
            base_id = ((model.get("info") or {}).get("base_model_id")) or ""
            models = getattr(request.app.state, "MODELS", {}) if request else {}
            model = models.get(base_id) if base_id else None
            if not model or "urlIdx" not in model:
                return None, None
        try:
            from open_webui.routers.openai import get_openai_connection

            url, _, _ = await get_openai_connection(model["urlIdx"])
        except Exception:
            log.debug("hermes media: no OpenAI connection for model", exc_info=True)
            return None, None
        parts = urllib.parse.urlsplit(url)
        if parts.hostname != self.valves.hermes_host:
            return None, None
        path = parts.path.rstrip("/")
        if path == "/v1":
            return "default", model
        m = re.fullmatch(r"/p/([a-z0-9][a-z0-9_-]*)/v1", path)
        return (m.group(1), model) if m else (None, None)

    @staticmethod
    async def _allowed(model: Optional[dict], user_id: str) -> bool:
        """True when Open WebUI's model access control lets this user use the model."""
        if not model:
            return False
        try:
            from open_webui.models.users import Users
            from open_webui.utils.models import get_filtered_models

            user = await Users.get_user_by_id(user_id)
            return bool(user) and bool(await get_filtered_models([model], user))
        except Exception:
            log.warning("hermes media: access check failed", exc_info=True)
            return False

    @staticmethod
    def _prefix(profile: str) -> str:
        home = HERMES_HOME if profile == "default" else f"{HERMES_HOME}/profiles/{profile}"
        return f"{home}/{MEDIA_SUBDIR}/"

    @staticmethod
    def _path_re() -> re.Pattern:
        # A path in backticks (may contain spaces) or a bare path, optionally the target of
        # a markdown link; both may carry a MEDIA: prefix. Trailing punctuation is split off
        # in _split.
        home = re.escape(HERMES_HOME)
        return re.compile(
            rf"`(?:MEDIA:\s*)?(?P<tpath>{home}/[^`\n]+)`"
            rf"|(?P<md>\]\()?(?:MEDIA:\s*)?(?P<path>{home}/[^\s`'\"<>()\[\]{{}}|*]+)"
        )

    @staticmethod
    def _raw(m: re.Match) -> str:
        return m.group("tpath") or m.group("path")

    @staticmethod
    def _split(path: str) -> tuple[str, str]:
        clean = path.rstrip(".,;:!?")
        return clean, path[len(clean):]

    def _local(self, profile: str, path: str) -> str:
        """The mounted file for an agent path, or raise ValueError."""
        prefix = self._prefix(profile)
        if not path.startswith(prefix):
            raise ValueError("not in this profile's media directory")
        root = os.path.realpath(os.path.join(self.valves.media_root, profile))
        local = os.path.realpath(os.path.join(root, path[len(prefix):]))
        if not local.startswith(root + os.sep):
            raise ValueError("outside the media directory")
        if not os.path.isfile(local):
            raise ValueError("not found")
        if os.path.getsize(local) > self.valves.max_bytes:
            raise ValueError("too large")
        return local

    async def _store(self, request, user_id: str, local: str, ctype: str) -> str:
        import io

        from fastapi import UploadFile
        from starlette.datastructures import Headers

        from open_webui.models.users import Users
        from open_webui.routers.files import upload_file_handler

        user = await Users.get_user_by_id(user_id)
        if not user:
            raise ValueError("user not found")
        with open(local, "rb") as f:
            data = f.read()
        upload = UploadFile(
            file=io.BytesIO(data),
            filename=os.path.basename(local),
            size=len(data),
            headers=Headers({"content-type": ctype}),
        )
        result = await upload_file_handler(
            request,
            file=upload,
            metadata={"source": "hermes-media"},
            process=False,
            process_in_background=False,
            user=user,
        )
        file_id = result.get("id") if isinstance(result, dict) else getattr(result, "id", None)
        if not file_id:
            raise ValueError("upload failed")
        return file_id

    @staticmethod
    def _replace_strings(value: Any, repl) -> Any:
        if isinstance(value, str):
            return repl(value)
        if isinstance(value, list):
            return [Filter._replace_strings(v, repl) for v in value]
        if isinstance(value, dict):
            return {k: Filter._replace_strings(v, repl) for k, v in value.items()}
        return value

    # -- filter hook -----------------------------------------------------------------

    async def outlet(
        self,
        body: dict,
        __user__: Optional[dict] = None,
        __model__: Optional[dict] = None,
        __request__=None,
    ) -> dict:
        messages = body.get("messages") or []
        target = next((m for m in messages if body.get("id") and m.get("id") == body["id"]), None)
        if target is None:
            target = next((m for m in reversed(messages) if m.get("role") == "assistant"), None)
        if not target or target.get("role") != "assistant" or not __user__ or __request__ is None:
            return body

        pattern = self._path_re()
        text = target.get("content") or ""
        found: list[str] = []
        for m in pattern.finditer(text):
            p, _ = self._split(self._raw(m))
            if p not in found:
                found.append(p)
        if not found:
            return body

        profile, source = await self._profile(__model__, __request__)
        if not profile:
            return body
        # Both the model in the chat and, for a workspace model, the Hermes model under it.
        if not (await self._allowed(__model__, __user__["id"]) and await self._allowed(source, __user__["id"])):
            log.warning("hermes media: user %s may not use model %s", __user__.get("id"), (__model__ or {}).get("id"))
            return body

        done: dict[str, tuple[str, bool]] = {}
        errors: dict[str, str] = {}
        for path in found[: self.valves.max_files]:
            try:
                local = self._local(profile, path)
                ctype = mimetypes.guess_type(local)[0] or "application/octet-stream"
                file_id = await self._store(__request__, __user__["id"], local, ctype)
                done[path] = (f"/api/v1/files/{file_id}/content", ctype in IMAGE_TYPES)
            except Exception as e:
                log.warning("hermes media: %s: %s", path, e)
                errors[path] = str(e)

        def one(m: re.Match) -> str:
            path, trail = self._split(self._raw(m))
            name = os.path.basename(path)
            if path in done:
                url, is_image = done[path]
                if m.group("md"):
                    return "](" + url + trail
                if is_image:
                    return f"![{name}]({url}){trail}"
                return f"📎 [{name}]({url}){trail}"
            if path in errors:
                return f"{m.group(0)} (couldn't attach: {errors[path]})"
            return m.group(0)

        def repl(s: str) -> str:
            return pattern.sub(one, s)

        target["content"] = repl(text)
        if target.get("output"):
            target["output"] = self._replace_strings(target["output"], repl)
        return body
