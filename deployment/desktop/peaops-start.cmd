@echo off
setlocal EnableExtensions
set "ROOT=%~dp0..\.."
set "SERVER=%ROOT%\deployment\server"
pushd "%SERVER%" >nul 2>&1
if errorlevel 1 goto :fail

set "LOG=%ROOT%\deployment\desktop\peaops-launcher.log"
if not exist "%LOG%" type nul > "%LOG%"

set "ENVFILE=%SERVER%\.env.production"
if not exist "%ENVFILE%" set "ENVFILE=%SERVER%\.env"
set "COMPOSE=docker compose --env-file "%ENVFILE%" -f docker-compose.production.yml"

>>"%LOG%" echo.
>>"%LOG%" echo ==== PeaOps start %DATE% %TIME% ====
%COMPOSE% up -d --remove-orphans >>"%LOG%" 2>&1
if errorlevel 1 goto :fail

rem Local demo proxy on 127.0.0.1:8090 is optional; production proxy is 8080/8443 on Windows.
if /i "%PEAOPS_DEMO%"=="1" (
  >>"%LOG%" echo Starting plain HTTP demo proxy on 127.0.0.1:8090
  %COMPOSE% -f docker-compose.local.yml up -d demo >>"%LOG%" 2>&1
  if errorlevel 1 goto :fail
)

>>"%LOG%" echo PeaOps started. UI: %PEAOPS_URL%
popd
endlocal
exit /b 0

:fail
>>"%LOG%" echo PeaOps failed to start. Is Docker Desktop running?
popd
endlocal
exit /b 1
