"""Fixed ciphertexts for both stored formats.

Generated once and kept verbatim, so a cryptography upgrade or a change to the
key derivation that would leave existing protected pastes unreadable fails
here instead of in production.
"""
import pytest
from cryptography.exceptions import InvalidTag
from cryptography.fernet import InvalidToken

from app.utils import decrypt_content, encrypt_content

PASSWORD = 'hunter2'
SLUG = 'AbC12345'
SECRET_KEY = 'test-secret-key'
PLAINTEXT = 'fixed vector é text'

V1 = ('enc:v1:gAAAAABrHHvsnlh5_CbYu70rEA3DPyc7ASK-kq6uWqimpmyEBZFiwvsppUDQPRu'
      'vDu4rOK3Pptf-BwIxidjPhHKfhkRU83V60qSItTGu8zbjTctitvrzY9U=')
V2 = ('enc:v2:V9DgUA_VhSJJr9P3EBleThyaaPZbgrf-B7D0TD8l2muM_OIoC0xFZV_UHwRQdri8'
      'bbTQaPwqAt9YMyKFSR9l6g==')


@pytest.mark.parametrize('stored', [V1, V2], ids=['v1', 'v2'])
def test_decrypts_fixed_vectors(stored):
    assert decrypt_content(stored, PASSWORD, SLUG, SECRET_KEY) == PLAINTEXT


@pytest.mark.parametrize('stored, error', [(V1, InvalidToken), (V2, InvalidTag)],
                         ids=['v1', 'v2'])
def test_wrong_password_slug_or_secret_fails(stored, error):
    with pytest.raises(error):
        decrypt_content(stored, 'wrong', SLUG, SECRET_KEY)
    with pytest.raises(error):
        decrypt_content(stored, PASSWORD, 'OtherSlg', SECRET_KEY)
    with pytest.raises(error):
        decrypt_content(stored, PASSWORD, SLUG, 'other-secret')


def test_round_trip_uses_v2():
    stored = encrypt_content(PLAINTEXT, PASSWORD, SLUG, SECRET_KEY)
    assert stored.startswith('enc:v2:')
    assert decrypt_content(stored, PASSWORD, SLUG, SECRET_KEY) == PLAINTEXT
