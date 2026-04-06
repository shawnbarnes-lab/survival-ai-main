const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('survivalai', {
  getBackendUrl:   () => ipcRenderer.invoke('get-backend-url'),
  getDataDir:      () => ipcRenderer.invoke('get-data-dir'),
  getUserDir:      () => ipcRenderer.invoke('get-user-dir'),
  getVersion:      () => ipcRenderer.invoke('get-version'),
  isDev:           () => ipcRenderer.invoke('is-dev'),

  openFileDialog:  () => ipcRenderer.invoke('open-file-dialog'),
  openDataFolder:  () => ipcRenderer.invoke('open-data-folder'),
  openUserFolder:  () => ipcRenderer.invoke('open-user-folder'),

  onBackendReady:  (cb) => ipcRenderer.on('backend-ready', cb),
  onBackendError:  (cb) => ipcRenderer.on('backend-error', (_e, msg) => cb(msg)),
});
