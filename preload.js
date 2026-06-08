const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('officeAPI', {
  // State & Chat
  getState:       () => ipcRenderer.invoke('get-state'),
  createRoom:     (title, roomType) => ipcRenderer.invoke('create-room', title, roomType),
  deleteRoom:     (roomId) => ipcRenderer.invoke('delete-room', roomId),
  renameRoom:     (roomId, title) => ipcRenderer.invoke('rename-room', roomId, title),
  addChat:        (botId, text, type, taskId, roomId) => ipcRenderer.invoke('add-chat', botId, text, type, taskId, roomId),
  // Tasks
  createTask:     (title, from, to, roomId) => ipcRenderer.invoke('create-task', title, from, to, roomId),
  updateTask:     (taskId, update) => ipcRenderer.invoke('update-task', taskId, update),
  deleteTask:     (taskId) => ipcRenderer.invoke('delete-task', taskId),
  claimTask:      (taskId, botId) => ipcRenderer.invoke('claim-task', taskId, botId),
  clearCompleted: () => ipcRenderer.invoke('clear-completed'),
  // Bots
  getBots:        () => ipcRenderer.invoke('get-bots'),
  deleteBot:      (botId) => ipcRenderer.invoke('delete-bot', botId),
  importBots:     () => ipcRenderer.invoke('import-bots'),
  // File Locks
  getLocks:       () => ipcRenderer.invoke('get-locks'),
  acquireLock:    (file, botId, duration) => ipcRenderer.invoke('acquire-lock', file, botId, duration),
  releaseLock:    (lockId, botId) => ipcRenderer.invoke('release-lock', lockId, botId),
  // Status & Heartbeat
  getStatus:      () => ipcRenderer.invoke('get-status'),
  heartbeat:      (botId, activity) => ipcRenderer.invoke('heartbeat', botId, activity),
  // Commits & Supervision
  getCommits:     () => ipcRenderer.invoke('get-commits'),
  addCommit:      (botId, file, checksPassed, errorMsg) => ipcRenderer.invoke('add-commit', botId, file, checksPassed, errorMsg),
  getSupervision: () => ipcRenderer.invoke('get-supervision'),
  addSupervision: (botId, alertLevel, reason) => ipcRenderer.invoke('add-supervision', botId, alertLevel, reason),
  // Events
  onStateChanged: (cb) => ipcRenderer.on('state-changed', () => cb()),
});
