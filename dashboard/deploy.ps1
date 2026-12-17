# Build the dashboard and deploy it to AWS Amplify Hosting ("deploy without Git").
# Usage (from the repo root or this folder):  .\dashboard\deploy.ps1
param(
    [string]$AppName = "agent-time-machine-dashboard",
    [string]$Branch = "main",
    [string]$Region = "us-east-1"
)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "Building..."
npm run build
if ($LASTEXITCODE -ne 0) { throw "build failed" }

# Python's zip uses forward slashes; Windows PowerShell 5's Compress-Archive does not, which breaks Amplify.
if (Test-Path dist.zip) { Remove-Item dist.zip }
python -c "import shutil; shutil.make_archive('dist', 'zip', 'dist')"

$appId = aws amplify list-apps --region $Region --query "apps[?name=='$AppName'].appId | [0]" --output text
if (-not $appId -or $appId -eq "None") {
    Write-Host "Creating Amplify app $AppName..."
    $appId = aws amplify create-app --name $AppName --region $Region --query "app.appId" --output text
    aws amplify create-branch --app-id $appId --branch-name $Branch --region $Region | Out-Null
}

$deployment = aws amplify create-deployment --app-id $appId --branch-name $Branch --region $Region | ConvertFrom-Json
Invoke-WebRequest -Uri $deployment.zipUploadUrl -Method Put -InFile dist.zip -ContentType "application/zip" -UseBasicParsing | Out-Null
aws amplify start-deployment --app-id $appId --branch-name $Branch --job-id $deployment.jobId --region $Region | Out-Null
Remove-Item dist.zip

Write-Host ""
Write-Host "Deployed. Live in about a minute at:  https://$Branch.$appId.amplifyapp.com" -ForegroundColor Green
