"""Exceptions raised by the Student Profile module."""

from __future__ import annotations

from .models import ChangePreview


class ProfileError(Exception):
    """Base class for profile errors."""


class ProfileValidationError(ProfileError, ValueError):
    """Input failed validation; nothing was saved."""


class NotFoundError(ProfileError, LookupError):
    """The requested student or record does not exist."""


class ConsentRequiredError(ProfileError):
    """A profile cannot be created without the student's consent."""


class ConfirmationRequiredError(ProfileError):
    """An important change needs explicit confirmation before it is saved.

    ``preview`` describes exactly what would change. Show it to the student,
    then repeat the call with ``confirmed=True``.
    """

    def __init__(self, preview: ChangePreview) -> None:
        self.preview = preview
        fields = ", ".join(preview.changed_fields) or preview.action
        super().__init__(f"Confirmation required to {preview.action} {preview.entity} {preview.entity_id}: {fields}")
