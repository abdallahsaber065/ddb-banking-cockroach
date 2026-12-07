$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root

pandoc report/report.md -o report/report.docx
& "D:\Apps\LibreOffice\program\soffice.com" --headless --convert-to pdf report/report.docx --outdir report
if (Test-Path report/report.pdf) {
    Move-Item -Force report/report.pdf "report/Project Report + DDB Banking.pdf"
}
Get-Item "report/Project Report + DDB Banking.pdf" | Select-Object Name, Length
