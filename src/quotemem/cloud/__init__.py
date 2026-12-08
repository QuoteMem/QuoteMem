"""The cloud copy: an end-to-end encrypted copy of one agent store in a folder the user picks.

The local store stays the only Writer and makes every model call; the folder only ever
holds ciphertext. One service (``service.CloudService``, a daemon thread inside
``quotemem serve``) copies the store on the user's schedule (manual, every 15 minutes,
hourly or daily) or when asked ("Sync now"), and replaces the copy under a new key at once
after a forget, an erase or a user's deletion, deleting every older copy.

- ``words``: the 24-word recovery key (the English mnemonic word list and its checksum).
- ``crypto``: the recovery key pair, the epoch keys and the seals of chunks, bodies and
  manifests (`AES-256-GCM`, `X25519`, `Ed25519`, `HKDF`).
- ``formats``: the byte formats of chunks, manifests, the head and the folder marker.
- ``target`` and ``folder``: the storage target interface and its folder implementation.
- ``snapshot``: the copy of the store at a quiet point, while the service keeps serving.
- ``state``: the private files in ``<data-dir>/cloud/``.
- ``runner``: one run against the target (copy, rotation, purge, takeover, turn-off).
- ``service``: the scheduler, the actions behind the routes and the status document.
- ``routes``: the JSON actions both route families answer.
- ``places``: the folders offered and the folder check.
- ``restore`` and ``relocate``: the offline restore on a new computer.
- ``cli``: ``quotemem cloud ...``.
"""
