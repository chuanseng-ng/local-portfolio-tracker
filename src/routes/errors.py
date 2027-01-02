"""One page, in the app's look, for an error that has none of its own."""

from __future__ import annotations

from flask import current_app, render_template
from flask.typing import ResponseReturnValue
from werkzeug.exceptions import HTTPException, MethodNotAllowed

# For when the page below cannot be drawn: it needs nothing of the app.
_BARE_PAGE = (
    '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
    "<title>Something went wrong</title></head>"
    "<body><h1>Something went wrong</h1>"
    "<p>The app could not finish that.</p></body></html>"
)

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
    try:
        page = render_template("error.html", heading=heading, sentence=sentence)
    except Exception as failure:
        # The page needs the session and the layout, which may be what is broken.
        current_app.logger.error(
            "Drawing the error page failed: %s", type(failure).__name__
        )
        return _BARE_PAGE, 500
    return page, status, headers
