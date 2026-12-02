from wuyin_desk.core.secrets import SecretStore


def test_secrets_roundtrip_does_not_store_plaintext(tmp_path):
    store = SecretStore(root=tmp_path, use_keyring=False)
    secret = "super-secret-value-not-in-file"
    store.save("okx", "key-id-alpha", secret, "phrase-value")
    loaded = store.load("okx")
    assert loaded == {"key": "key-id-alpha", "secret": secret, "password": "phrase-value"}
    blob = (tmp_path / "secrets.bin").read_bytes()
    assert secret.encode() not in blob
    assert b"phrase-value" not in blob
    mode = (tmp_path / "master.key").stat().st_mode & 0o777
    assert mode == 0o600
