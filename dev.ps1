# Launch both the Python backend (:8080) and Next.js frontend (:3000) together.
$ErrorActionPreference = "Stop"

$backend = Start-Process -FilePath "python" -ArgumentList "server.py" -WorkingDirectory $PSScriptRoot -PassThru -NoNewWindow
Write-Host "Started Python backend (PID $($backend.Id)) on http://127.0.0.1:8080" -ForegroundColor Green

try {
    Set-Location (Join-Path $PSScriptRoot "web")
    npm run dev
} finally {
    if ($backend -and !$backend.HasExited) {
        Stop-Process -Id $backend.Id -Force -ErrorAction SilentlyContinue
        Write-Host "Stopped Python backend." -ForegroundColor Yellow
    }
}
