"""One page, in the app's look, for an error that has none of its own."""

from __future__ import annotations

from flask import render_template
from flask.typing import ResponseReturnValue
from werkzeug.exceptions import HTTPException, MethodNotAllowed

# The heading and sentence for each status; nothing of the cause is shown.
_WORDS = {
    400: (
        "That request could not be read",
        "Go back, reload the page and try again.",
    ),
    405: (
        "That cannot be done here",
        "This address does not take that kind of request. "
        "Go back, reload the page and try again.",
    ),
    413: (
        "That was too large to send",
        "Go back and send something smaller.",
    ),
    500: (
        "Something went wrong",
        "The app could not finish that. If you were saving something, "
        "check whether it is there before you try again.",
    ),
}


def error_page(error: HTTPException) -> ResponseReturnValue:
    status = error.code or 500
    heading, sentence = _WORDS[status]
    headers = {}
    if isinstance(error, MethodNotAllowed) and error.valid_methods:
        headers["Allow"] = ", ".join(error.valid_methods)
    page = render_template("error.html", heading=heading, sentence=sentence)
    return page, status, headers
