@echo off
title GEI VPN - Steam Unblock & Gaming <75ms
cd /d "%~dp0"
pythonw main.py 2>nul || python main.py
