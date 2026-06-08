const { app, BrowserWindow, Menu, ipcMain } = require('electron');
const path = require('path');
const http = require('http');

const API_PORT = 18902;
const API_BASE = `http://127.0.0.1:${API_PORT}`;

let mainWindow = null;
let backendProcess = null;

function startBackend() {
  const { spawn } = require('child_process');
  const fs = require('fs');
  const serverPath = path.join(__dirname, 'server.py');
  if (!fs.existsSync(serverPath)) return;
  backendProcess = spawn('python', [serverPath], { windowsHide: true, stdio: 'ignore' });
  backendProcess.on('error', () => { backendProcess = null; });
}

function stopBackend() {
  if (backendProcess) { backendProcess.kill(); backendProcess = null; }
}

// ── API Helpers ──
function apiRequest(method, urlPath, body) {
  return new Promise((resolve, reject) => {
    const url = new URL(urlPath, API_BASE);
    const data = body ? JSON.stringify(body) : null;
    const opts = {
      hostname: url.hostname,
      port: url.port,
      path: url.pathname + url.search,
      method: method,
      headers: { 'Content-Type': 'application/json' },
    };
    const req = http.request(opts, (res) => {
      let raw = '';
      res.on('data', chunk => raw += chunk);
      res.on('end', () => {
        try { resolve(JSON.parse(raw)); }
        catch (e) { resolve({ ok: false, msg: raw }); }
      });
    });
    req.on('error', (e) => resolve({ ok: false, msg: e.message }));
    if (data) req.write(data);
    req.end();
  });
}

// ── IPC Handlers (all proxy to Flask API) ──
ipcMain.handle('get-state', () => apiRequest('GET', '/api/state'));
ipcMain.handle('create-room', (_, title, roomType) =>
  apiRequest('POST', '/api/rooms', { title, room_type: roomType || 'chat' }));
ipcMain.handle('delete-room', (_, roomId) =>
  apiRequest('DELETE', `/api/rooms/${roomId}`));
ipcMain.handle('rename-room', (_, roomId, newTitle) =>
  apiRequest('PATCH', `/api/rooms/${roomId}`, { title: newTitle }));
ipcMain.handle('create-task', (_, title, from, to, roomId) =>
  apiRequest('POST', '/api/tasks', { title, from_bot: from, to_bot: to, room_id: roomId }));
ipcMain.handle('update-task', (_, taskId, update) =>
  apiRequest('PATCH', `/api/tasks/${taskId}`, update));
ipcMain.handle('delete-task', (_, taskId) =>
  apiRequest('DELETE', `/api/tasks/${taskId}`));
ipcMain.handle('add-chat', (_, botId, text, type, taskId, roomId) =>
  apiRequest('POST', '/api/chat', { bot_id: botId, text, type, task_id: taskId, room_id: roomId }));
ipcMain.handle('clear-completed', () =>
  apiRequest('POST', '/api/tasks/clear-completed'));
ipcMain.handle('get-history', () =>
  apiRequest('GET', '/api/history'));
ipcMain.handle('get-bots', () =>
  apiRequest('GET', '/api/bots'));
ipcMain.handle('delete-bot', (_, botId) =>
  apiRequest('DELETE', `/api/bots/${botId}`));
ipcMain.handle('add-bot', (_, bot) =>
  apiRequest('POST', '/api/bots', bot));
ipcMain.handle('reset-bots', () =>
  apiRequest('POST', '/api/bots/reset'));
ipcMain.handle('health', () =>
  apiRequest('GET', '/api/health'));
// Collaboration
ipcMain.handle('get-locks', () =>
  apiRequest('GET', '/api/locks'));
ipcMain.handle('acquire-lock', (_, file, botId, duration) =>
  apiRequest('POST', '/api/lock', { file, bot_id: botId, duration_sec: duration || 300 }));
ipcMain.handle('release-lock', (_, lockId, botId) =>
  apiRequest('DELETE', `/api/lock/${lockId}`, { bot_id: botId }));
ipcMain.handle('heartbeat', (_, botId, activity) =>
  apiRequest('POST', '/api/heartbeat', { bot_id: botId, activity }));
ipcMain.handle('get-status', () =>
  apiRequest('GET', '/api/status'));
ipcMain.handle('claim-task', (_, taskId, botId) =>
  apiRequest('POST', `/api/tasks/${taskId}/claim`, { bot_id: botId }));
ipcMain.handle('get-commits', () =>
  apiRequest('GET', '/api/commits'));
ipcMain.handle('add-commit', (_, botId, file, checksPassed, errorMsg) =>
  apiRequest('POST', '/api/commit', { bot_id: botId, file, checks_passed: checksPassed, error_msg: errorMsg }));
ipcMain.handle('get-supervision', () =>
  apiRequest('GET', '/api/supervision'));
ipcMain.handle('add-supervision', (_, botId, alertLevel, reason) =>
  apiRequest('POST', '/api/supervision', { bot_id: botId, alert_level: alertLevel, reason }));

// ── Window ──
function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1280,
    height: 800,
    minWidth: 900,
    minHeight: 600,
    title: 'AI Office 3.0',
    icon: path.join(__dirname, 'icon.ico'),
    webPreferences: {
      nodeIntegration: false,
      contextIsolation: true,
      preload: path.join(__dirname, 'preload.js'),
    },
  });
  mainWindow.loadFile('ng.html');
  mainWindow.setTitle('神经花园 — AI Office 3.0');
}

const menuTemplate = [
  {
    label: '文件',
    submenu: [
      { label: '刷新', accelerator: 'CmdOrCtrl+R', click: (_, win) => win && win.reload() },
      { type: 'separator' },
      { label: '退出', accelerator: 'CmdOrCtrl+Q', click: () => app.quit() },
    ],
  },
  {
    label: '视图',
    submenu: [
      { label: '重新加载', role: 'reload' },
      { label: '开发者工具', role: 'toggleDevTools' },
    ],
  },
];

app.whenReady().then(() => {
  Menu.setApplicationMenu(Menu.buildFromTemplate(menuTemplate));
  startBackend();
  createWindow();
});

app.on('window-all-closed', () => {
  stopBackend();
  app.quit();
});
