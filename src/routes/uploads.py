"""The routes that take an uploaded file: held in memory, and allowed to be
larger than other forms.

Each says here which endpoint it is, how large a file it takes and what its own
page answers to a larger one.
"""

from __future__ import annotations

import io
from collections.abc import Callable
from typing import IO

from flask import Request, request
from flask.typing import ResponseReturnValue
from werkzeug.exceptions import RequestEntityTooLarge

from routes.errors import error_page
from setup.auth import require_login

# The rest of the form, around a file of the largest size.
_FORM_ROOM = 64 * 1024
_UPLOADS: dict[str, tuple[int, Callable[[], str]]] = {}


def accept(endpoint: str, max_bytes: int, too_large_page: Callable[[], str]) -> None:
    _UPLOADS[endpoint] = (max_bytes, too_large_page)


class UploadRequest(Request):
    """Holds an uploaded file in memory.

    Werkzeug would put a large one in a temporary file. The size of a request is
    limited, so this is bounded.
    """

    def _get_file_stream(
        self,
        total_content_length: int | None,
        content_type: str | None,
        filename: str | None = None,
        content_length: int | None = None,
    ) -> IO[bytes]:
        return io.BytesIO()


def admit_upload() -> ResponseReturnValue | None:
    """before_request: let the upload be larger than other forms.

    It must run before anything reads the form, CSRF protection included, and
    so asks for the login itself: only the owner gets the larger limit.
    """
    upload = _UPLOADS.get(request.endpoint or "")
    if upload is None:
        return None
    if refused := require_login():
        return refused
    request.max_content_length = upload[0] + _FORM_ROOM
    return None


def too_large(error: RequestEntityTooLarge) -> ResponseReturnValue:
    """A sentence on the upload's own page; other routes get the app's error page."""
    upload = _UPLOADS.get(request.endpoint or "")
    if upload is None:
        return error_page(error)
    return upload[1](), 413
