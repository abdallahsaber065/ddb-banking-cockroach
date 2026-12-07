param(
    [int]$LoadSeconds = 60,
    [int]$DownAfter = 10,
    [int]$DownFor = 12
)

$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root

$out = "loadtest/results/load_failover.json"
Remove-Item $out -ErrorAction SilentlyContinue

Write-Host "starting $LoadSeconds s of load"
docker compose exec -d api python loadtest/run.py --clients 30 --duration $LoadSeconds --accounts 60 --out $out

Start-Sleep -Seconds $DownAfter
Write-Host "stopping roach2"
docker compose stop roach2 | Out-Null
Start-Sleep -Seconds 2
Write-Host "health during outage:"
docker compose exec -T api python -c "import urllib.request;print(urllib.request.urlopen('http://localhost:8000/health',timeout=5).read().decode())"

Start-Sleep -Seconds ($DownFor - 2)
Write-Host "starting roach2"
docker compose start roach2 | Out-Null
Start-Sleep -Seconds 3
Write-Host "health after restart:"
docker compose exec -T api python -c "import urllib.request;print(urllib.request.urlopen('http://localhost:8000/health',timeout=5).read().decode())"

for ($i = 0; $i -lt 60; $i++) {
    if (Test-Path $out) { break }
    Start-Sleep -Seconds 2
}

if (-not (Test-Path $out)) { throw "load result was not written" }
Get-Content $out
