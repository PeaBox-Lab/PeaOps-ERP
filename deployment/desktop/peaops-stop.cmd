@echo off
setlocal EnableExtensions
set "ROOT=%~dp0..\.."
set "SERVER=%ROOT%\deployment\server"
set "LOG=%ROOT%\deployment\desktop\peaops-launcher.log"
pushd "%SERVER%" >nul 2>&1
if errorlevel 1 goto :fail

set "ENVFILE=%SERVER%\.env.production"
if not exist "%ENVFILE%" set "ENVFILE=%SERVER%\.env"
set "COMPOSE=docker compose --env-file "%ENVFILE%" -f docker-compose.production.yml"

>>"%LOG%" echo ==== PeaOps stop %DATE% %TIME% ====
%COMPOSE% -f docker-compose.local.yml down >>"%LOG%" 2>&1
if errorlevel 1 goto :fail
popd
endlocal
exit /b 0
:fail
>>"%LOG%" echo PeaOps stop failed. Is Docker Desktop running?
popd
endlocal
exit /b 1
