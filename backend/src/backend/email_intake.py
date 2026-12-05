"""Connect the reference mail API and IMAP worker to Finance."""

from fastapi import FastAPI

from backend.routes import mail


def register_email_intake(app: FastAPI) -> None:
    app.include_router(mail.router, prefix="/api")
