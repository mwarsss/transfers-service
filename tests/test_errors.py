"""Every business-rule exception maps to a deliberate 4xx status. No database needed."""

import pytest

from app import exceptions
from app.errors import status_for


def all_subclasses(cls):
    for sub in cls.__subclasses__():
        yield sub
        yield from all_subclasses(sub)


@pytest.mark.parametrize("cls", list(all_subclasses(exceptions.DomainError)))
def test_every_domain_error_has_a_client_status_and_code(cls):
    exc = cls("message")
    assert 400 <= status_for(exc) < 500
    assert cls.code != exceptions.DomainError.code


@pytest.mark.parametrize(
    ("cls", "status"),
    [
        (exceptions.UnknownCustomer, 400),
        (exceptions.RecipientNotOwned, 400),
        (exceptions.TransferNotFound, 404),
        (exceptions.CustomerNotFound, 404),
        (exceptions.TransferNotCancellable, 409),
        (exceptions.IdempotencyKeyReused, 422),
    ],
)
def test_status_codes(cls, status):
    assert status_for(cls("message")) == status
