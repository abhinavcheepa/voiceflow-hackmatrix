# Security Scan & Secret Leak Detection Runbook

## Pinned Gitleaks Configuration

To ensure deterministic, reproducible vulnerability and secret-leak detection across all environments, gitleaks is pinned to:
- **Image**: `zricethezav/gitleaks:v8.21.2`
- **Digest**: `sha256:0e99e8821643ea5b235718642b93bb32486af9c8162c8b8731f7cbdc951a7f46`

## Reproducible Scan Command

Run the containerized detection tool from the repository root:

```bash
docker run --rm -v "${PWD}:/path" zricethezav/gitleaks:v8.21.2 detect --source="/path" --verbose --report-path="/path/gitleaks-report.json"
```

In PowerShell on Windows:
```powershell
docker run --rm -v "${PWD}:/path" zricethezav/gitleaks:v8.21.2 detect --source="/path" --verbose --report-path="/path/gitleaks-report.json"
```

## Exit Codes
- `0`: Scan complete, zero leaks detected.
- `1`: Leaks detected; inspect `gitleaks-report.json` for details.
