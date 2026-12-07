# Security and private data

The repository contains source code, documentation and synthetic test generators. It does not distribute voice recordings, trained weights, API keys, SSH passwords or local workspace databases.

Runtime data belongs in the ignored workspace directory. Keep backups and exported model packages outside version control. Git ignore rules do not protect a file that has already been committed, and removing a file from the latest revision does not remove it from Git history.

Before sharing a checkout, run `python scripts/check_source_hygiene.py` and manually review the staged diff and commit metadata. The scanner is heuristic and cannot detect every credential format. The initial hosted snapshot intentionally starts a new Git history rather than uploading private development history.

The management server binds to the local machine. Do not expose it to the public internet. Mobile upload is an explicitly enabled, temporary local-network service. Voice checks send audio to the provider the user configures; review that provider's data policy before using private recordings.

Do not include credentials, private recordings, user directories or unredacted logs in public issues. Use the repository's private vulnerability reporting facility if available; otherwise request a private reporting channel without posting sensitive details. If a credential is exposed, revoke or rotate it at its provider; deleting the visible file alone is insufficient.
