const { app, BrowserWindow, ipcMain, dialog, shell } = require('electron');
const path = require('path');
const { spawn } = require('child_process');
const http = require('http');
const fs = require('fs');

const isDev = process.argv.includes('--dev') || !app.isPackaged;
const PORT = 8712;

let mainWindow = null;
let backendProcess = null;
let ollamaProcess = null;

// ─── Data directory ─────────────────────────────────────────────────────────
function getDataDir() {
  // Env override (for dev pointing at existing rag_project)
  if (process.env.SURVIVALAI_DATA_DIR) return process.env.SURVIVALAI_DATA_DIR;
  // Packaged: data/ next to the exe
  if (!isDev) return path.join(path.dirname(app.getPath('exe')), 'data');
  // Dev default: sibling rag_project folder
  return path.join(__dirname, '..', 'rag_project');
}

function getUserDataDir() {
  return path.join(app.getPath('userData'), 'user_docs');
}

// ─── Backend ─────────────────────────────────────────────────────────────────
function startBackend() {
  const dataDir = getDataDir();
  const userDir = getUserDataDir();

  fs.mkdirSync(userDir, { recursive: true });

  const env = {
    ...process.env,
    SURVIVALAI_DATA_DIR: dataDir,
    SURVIVALAI_USER_DIR: userDir,
    RAG_PORT: String(PORT),
    PYTHONUNBUFFERED: '1',
  };

  if (isDev) {
    // Dev: use python3 on Linux, python on Windows (conda env)
    const pythonCmd = process.platform === 'win32' ? 'python' : 'python3';
    const scriptPath = path.join(__dirname, 'backend', 'service.py');
    backendProcess = spawn(pythonCmd, [scriptPath], { env, cwd: __dirname });
  } else {
    // Packaged: use compiled service.exe
    const exePath = path.join(process.resourcesPath, 'backend', 'service.exe');
    backendProcess = spawn(exePath, [], { env, cwd: path.dirname(exePath) });
  }

  backendProcess.stdout.on('data', d => console.log('[backend]', d.toString().trim()));
  backendProcess.stderr.on('data', d => console.error('[backend]', d.toString().trim()));
  backendProcess.on('exit', (code) => {
    console.log(`[backend] exited with code ${code}`);
    backendProcess = null;
  });
}

function stopBackend() {
  if (backendProcess) {
    backendProcess.kill();
    backendProcess = null;
  }
  if (ollamaProcess) {
    ollamaProcess.kill();
    ollamaProcess = null;
  }
}

function waitForBackend(retries = 60, delayMs = 2000) {
  return new Promise((resolve, reject) => {
    const attempt = (n) => {
      http.get(`http://127.0.0.1:${PORT}/health`, (res) => {
        if (res.statusCode === 200) return resolve();
        retry(n);
      }).on('error', () => retry(n));
    };
    const retry = (n) => {
      if (n <= 0) return reject(new Error('Backend did not start in time'));
      setTimeout(() => attempt(n - 1), delayMs);
    };
    attempt(retries);
  });
}

// ─── Window ──────────────────────────────────────────────────────────────────
function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1280,
    height: 860,
    minWidth: 900,
    minHeight: 600,
    backgroundColor: '#0b0f0b',
    title: 'SurvivalAI PC Edition',
    icon: path.join(__dirname, 'assets', 'icon.ico'),
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  mainWindow.loadFile(path.join(__dirname, 'renderer', 'index.html'));
  mainWindow.on('closed', () => { mainWindow = null; });

  if (isDev) mainWindow.webContents.openDevTools({ mode: 'detach' });
}

// ─── IPC handlers ────────────────────────────────────────────────────────────
ipcMain.handle('get-backend-url', () => `http://127.0.0.1:${PORT}`);
ipcMain.handle('get-data-dir', () => getDataDir());
ipcMain.handle('get-user-dir', () => getUserDataDir());
ipcMain.handle('get-version', () => app.getVersion());
ipcMain.handle('is-dev', () => isDev);

ipcMain.handle('open-file-dialog', async () => {
  const result = await dialog.showOpenDialog(mainWindow, {
    title: 'Add documents to SurvivalAI',
    properties: ['openFile', 'multiSelections'],
    filters: [
      { name: 'Documents', extensions: ['pdf', 'txt', 'docx', 'md', 'rtf', 'csv'] },
      { name: 'All Files', extensions: ['*'] },
    ],
  });
  return result.canceled ? [] : result.filePaths;
});

ipcMain.handle('open-data-folder', () => {
  shell.openPath(getDataDir());
});

ipcMain.handle('open-user-folder', () => {
  shell.openPath(getUserDataDir());
});

// ─── App lifecycle ────────────────────────────────────────────────────────────
app.whenReady().then(async () => {
  startBackend();

  // Show window immediately with a loading screen while backend warms up
  createWindow();

  try {
    await waitForBackend();
    mainWindow?.webContents.send('backend-ready');
  } catch (err) {
    mainWindow?.webContents.send('backend-error', err.message);
  }
});

app.on('window-all-closed', () => {
  stopBackend();
  if (process.platform !== 'darwin') app.quit();
});

app.on('activate', () => {
  if (BrowserWindow.getAllWindows().length === 0) createWindow();
});

app.on('before-quit', stopBackend);
