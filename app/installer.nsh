; SurvivalAI NSIS custom installer script
; Included by electron-builder via package.json nsis.include

!macro customInstall
  ; Set estimated install size for Add/Remove Programs (~32 GB = 33554432 KB)
  WriteRegDWORD SHCTX "Software\Microsoft\Windows\CurrentVersion\Uninstall\${UNINSTALL_APP_KEY}" \
    "EstimatedSize" 33554432
!macroend

!macro customUnInstall
  ; Clean up bundled data on uninstall (user docs in AppData are preserved)
  RMDir /r "$INSTDIR\resources\data"
  RMDir /r "$INSTDIR\resources\backend"
!macroend
