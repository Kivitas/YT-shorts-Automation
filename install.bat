@echo off
rem =============================================================================
rem AutoShorts Studio - One-Click Installer for Windows
rem
rem Runs start.bat --install to prepare Python, Kinetic, Kokoro and Remotion.
rem The launcher installs FFmpeg if needed and attempts the optional Raea setup.
rem =============================================================================
setlocal EnableExtensions EnableDelayedExpansion
title AutoShorts Studio Installer
cd /d "%~dp0"

echo ========================================================================
echo  AutoShorts Studio - Complete Installation ^& Dependency Setup
echo ========================================================================
echo.
call "%~dp0start.bat" --install %*
exit /b %ERRORLEVEL%
