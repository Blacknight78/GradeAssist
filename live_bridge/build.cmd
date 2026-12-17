@echo off
setlocal
call "%ProgramFiles(x86)%\Microsoft Visual Studio\18\BuildTools\VC\Auxiliary\Build\vcvars64.bat"
if errorlevel 1 exit /b 1
cl /nologo /W4 /O2 /MT /std:c++20 /I..\live_test\sdk_release\sdk bridge.cpp /LD /Fe:plugin\grade_assist_live.dll
exit /b %errorlevel%
