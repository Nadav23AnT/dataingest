# Security

Please report a vulnerability privately through GitHub: **Security > Report a vulnerability** in this repository. Do not open a public issue.

Useful to know when reviewing:

- The local API listens on `127.0.0.1` only and needs a token that changes on every launch.
- Scanned files are opened read-only, and documents are parsed in separate processes with a time limit.
- Text inside documents is untrusted. The prompt tells the model to ignore instructions in it, and an answer can only sort a file, never run anything.
- API keys, AWS keys and Google sign-ins entered in the app are saved unencrypted in the user's data folder, readable by that user.
