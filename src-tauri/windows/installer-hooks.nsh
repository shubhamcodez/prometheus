; Close the UI and sidecar so NSIS can overwrite prometheus-backend.exe.
; Do not use nsExec::ExecToLog. On a first install taskkill writes
; "ERROR: The process ... not found." into the installer's detail list.
Var PrometheusStopped

!macro PrometheusStopImage IMAGE
  nsExec::ExecToStack 'taskkill /F /T /IM "${IMAGE}"'
  Pop $0
  Pop $1
  ${If} $0 = 0
    StrCpy $PrometheusStopped 1
  ${EndIf}
  ClearErrors
!macroend

!macro PrometheusStopRunning
  StrCpy $PrometheusStopped 0
  !insertmacro PrometheusStopImage "Prometheus.exe"
  !insertmacro PrometheusStopImage "prometheus-backend.exe"
  ${If} $PrometheusStopped = 1
    Sleep 1500
  ${EndIf}
  ClearErrors
!macroend

!macro NSIS_HOOK_PREINSTALL
  !insertmacro PrometheusStopRunning
  IfFileExists "$INSTDIR\prometheus-backend.exe" 0 prometheus_preinstall_done
    ClearErrors
    Delete "$INSTDIR\prometheus-backend.exe"
    IfErrors 0 prometheus_preinstall_done
      Delete /REBOOTOK "$INSTDIR\prometheus-backend.exe"
  prometheus_preinstall_done:
  ClearErrors
!macroend

!macro NSIS_HOOK_PREUNINSTALL
  !insertmacro PrometheusStopRunning
!macroend
