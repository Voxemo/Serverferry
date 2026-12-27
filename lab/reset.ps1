# Rebuild the lab from scratch. Deletes only the containers and volumes of the
# Compose project "serverferry-lab" (test servers, sample projects, registry content).
#   powershell -ExecutionPolicy Bypass -File lab\reset.ps1
$compose = Join-Path $PSScriptRoot 'docker-compose.yml'

function Invoke-Docker {
    & docker @args
    if ($LASTEXITCODE -ne 0) { throw "docker $args failed" }
}

if (-not (& docker network ls --quiet --filter 'name=^serverferry$')) {
    throw 'The network serverferry does not exist yet. Start the app first: docker compose up -d'
}

Invoke-Docker compose -f $compose down --volumes --remove-orphans
Invoke-Docker compose -f $compose up -d --build
Write-Host 'Waiting for the servers (about a minute)...'
Invoke-Docker compose -f $compose up -d --wait lab-password lab-otp-first lab-otp-last lab-systemd
Invoke-Docker compose -f $compose ps
