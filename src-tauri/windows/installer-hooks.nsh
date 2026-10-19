; Close the UI and sidecar so NSIS can overwrite prometheus-backend.exe.
!macro NSIS_HOOK_PREINSTALL
  nsExec::ExecToLog 'taskkill /F /T /IM Prometheus.exe'
  Pop $0
  nsExec::ExecToLog 'taskkill /F /T /IM prometheus-backend.exe'
  Pop $0
  Sleep 1500
  ClearErrors
  Delete "$INSTDIR\prometheus-backend.exe"
  IfErrors 0 +2
    Delete /REBOOTOK "$INSTDIR\prometheus-backend.exe"
!macroend

!macro NSIS_HOOK_PREUNINSTALL
  nsExec::ExecToLog 'taskkill /F /T /IM Prometheus.exe'
  Pop $0
  nsExec::ExecToLog 'taskkill /F /T /IM prometheus-backend.exe'
  Pop $0
  Sleep 1500
!macroend
