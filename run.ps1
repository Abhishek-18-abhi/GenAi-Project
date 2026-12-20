$ErrorActionPreference='Stop'
Set-Location $PSScriptRoot
$python=(Resolve-Path .venv/Scripts/python.exe).Path
function Start-DocuMindService([int]$Port,[string]$Directory,[string]$Arguments) {
    if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
        Write-Output "Port $Port is already in use. Skipped."
        return
    }
    $proc=Start-Process -WindowStyle Hidden -FilePath $python -WorkingDirectory (Resolve-Path $Directory).Path -ArgumentList $Arguments -PassThru -RedirectStandardError "$Directory/error.log" -RedirectStandardOutput "$Directory/service.log"
    Write-Output "$Directory PID $($proc.Id) on http://127.0.0.1:$Port"
}
Start-DocuMindService 8012 backend 'serve.py'
Start-DocuMindService 8502 frontend '-m streamlit run app.py --server.address 127.0.0.1 --server.port 8502 --server.headless true --browser.gatherUsageStats false'
