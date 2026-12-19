# Security Policy

## Supported Versions

| Version | Supported          |
| ------- | ------------------ |
| 1.9.x   | :white_check_mark: |
| < 1.9   | :x:                |

## Reporting a Vulnerability

If you discover a security vulnerability in Image Deduplicator,
please follow these steps:

1. **Do not** create a public GitHub issue

2. Email the security team at [info@tuxxle.org](mailto:info@tuxxle.org)
   with:
   - A clear description of the vulnerability
   - Steps to reproduce the issue
   - Any relevant logs or screenshots
   - Your contact information

We will respond to your report within 48 hours and keep you updated on
our progress.

## Security Considerations

### Data Protection

- Image hashes and ML embeddings are stored locally in the cache
  directory (SQLite databases, never uploaded anywhere)
- No image data is transmitted over the network; ML inference runs
  fully offline via PyTorch
- The only network access is the optional update check against the
  GitHub releases page and the one-time download of PyTorch model
  weights (~45 MB) the first time ML detection is enabled
- Temporary files are securely deleted after processing

### File Operations

- All file operations are performed with appropriate permissions
- File deletions can be undone using the built-in undo functionality
- Users are prompted for confirmation before performing destructive actions

### Dependencies

- All third-party dependencies are regularly updated
- Dependencies are verified for known vulnerabilities
- PyTorch/torchvision is an optional dependency used only for ML
  duplicate detection; the application works fully without it

## Best Practices

1. **Keep the Application Updated**

   - Always use the latest version of Image Deduplicator
   - Regularly check for updates

2. **File Permissions**

   - Run the application with the minimum required permissions
   - Be cautious when granting write access to system directories

3. **Data Backup**

   - Always maintain backups of important files
   - Consider using the "Preview" feature before deleting duplicates

## Security Features

- **Signed Releases**: Windows executables are signed with the Tuxxle
  code-signing certificate (SHA-256, DigiCert timestamped)

- **Safe Deletion**: Files are moved to the system trash via `send2trash`,
  not permanently deleted

- **Local-Only Processing**: all analysis (hashing, clustering, ML
  embeddings) happens on the local machine; no telemetry or remote
  image upload of any kind

- **Progress Saving**: Progress is saved securely and can be resumed

- **Undo Functionality**: Accidental deletions can be undone

- **Memory Safety**: Safe memory management for large image collections

## Known Issues

For a list of known security issues, please check our
[GitHub Security Advisories][advisories].

[advisories]: https://github.com/Nsfr750/Images-Deduplicator/security/advisories
