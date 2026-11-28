const form = document.querySelector('#download-form');
const urlInput = document.querySelector('#video-url');
const paste = document.querySelector('#paste');
const submit = document.querySelector('#download');
const submitLabel = document.querySelector('#download-label');
const formatOptions = form.querySelector('fieldset');
const formats = form.elements.format;
const autoDownload = document.querySelector('#auto-download');
const statusPanel = document.querySelector('#status');
const statusText = document.querySelector('#status-text');

const autoKey = 'clippocket.auto-download-shares';
const formatKey = 'clippocket.download-format';
const downloadMessages = {
  working: 'Preparing your clip. Keep ClipPocket open.',
  success: 'Saved to Downloads.',
  error: 'The download could not finish. Try again.',
};
let pendingSharedLink = '';
let priorSuccess = '';

function readPreference(key) {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writePreference(key, value) {
  try {
    localStorage.setItem(key, value);
  } catch {
    // Preferences still apply for the current session.
  }
}

autoDownload.checked = readPreference(autoKey) === 'on';
const savedFormat = readPreference(formatKey);
if (savedFormat === 'mp4' || savedFormat === 'mp3') formats.value = savedFormat;
autoDownload.addEventListener('change', () => writePreference(autoKey, autoDownload.checked ? 'on' : 'off'));
formatOptions.addEventListener('change', () => writePreference(formatKey, formats.value));

function showStatus(message, kind) {
  statusPanel.hidden = false;
  statusPanel.dataset.kind = kind;
  statusText.textContent = message;
}

function clearStatus() {
  statusPanel.hidden = true;
  statusText.textContent = '';
  urlInput.removeAttribute('aria-invalid');
}

function cleanSharedLink(text) {
  const value = text.trim();
  const link = value.match(/https?:\/\/[^\s<>"“”]+/i)?.[0] ?? value;
  return link.replace(/[),.;!?\]}]+$/, '');
}

function supportedSharedLink(text) {
  if (typeof text !== 'string' || text.length > 4096) return '';
  const links = text.match(/https?:\/\/[^\s<>"“”]+/gi) ?? [];
  try {
    for (const link of links) {
      const url = cleanSharedLink(link);
      if (window.ClipPocketAndroid.supports(url)) return url;
    }
  } catch {
    // The current Android bridge must recognize a URL before it can auto-download.
  }
  return '';
}

function setBusy(busy) {
  submit.disabled = busy;
  paste.disabled = busy;
  urlInput.readOnly = busy;
  formatOptions.disabled = busy;
  submitLabel.textContent = busy ? 'Preparing download…' : 'Download';
}

window.clipPocketReceiveShare = (text) => {
  const url = supportedSharedLink(text);
  if (!url) {
    if (!submit.disabled && statusPanel.dataset.kind !== 'success') {
      showStatus('Share a public YouTube or TikTok video link.', 'error');
    }
    return;
  }
  if (submit.disabled) {
    if (url !== urlInput.value) pendingSharedLink = url;
    return;
  }
  urlInput.value = url;
  clearStatus();
  if (autoDownload.checked) startDownload(url);
};

window.clipPocketNativeResult = (kind, message) => {
  if (!Object.hasOwn(downloadMessages, kind)) return;
  const result = typeof message === 'string' && message.trim() ? message : downloadMessages[kind];
  const working = kind === 'working';
  setBusy(working);
  const precedingResult = kind === 'success' ? '' : priorSuccess;
  showStatus(precedingResult ? `${precedingResult} ${result}` : result, kind);
  if (working) return;

  priorSuccess = '';
  if (!pendingSharedLink) return;
  const queued = pendingSharedLink;
  pendingSharedLink = '';
  urlInput.value = queued;
  if (autoDownload.checked) startDownload(queued, kind === 'success' ? result : precedingResult);
};

urlInput.addEventListener('input', clearStatus);
urlInput.addEventListener('paste', (event) => {
  const value = event.clipboardData?.getData('text');
  if (!value || urlInput.selectionStart !== 0 || urlInput.selectionEnd !== urlInput.value.length) return;
  event.preventDefault();
  urlInput.value = cleanSharedLink(value);
  clearStatus();
});

paste.addEventListener('click', () => {
  try {
    const value = window.ClipPocketAndroid.paste();
    if (typeof value === 'string' && value.trim()) {
      urlInput.value = cleanSharedLink(value);
      clearStatus();
      return;
    }
    showStatus('Your clipboard is empty. Copy a video link first.', 'notice');
  } catch {
    showStatus('Touch and hold the video link field, then choose Paste.', 'notice');
    urlInput.focus();
  }
});

function invalidLink(message) {
  urlInput.setAttribute('aria-invalid', 'true');
  showStatus(message, 'error');
  urlInput.focus();
}

function startDownload(url, precedingSuccess = '') {
  const format = formats.value;
  priorSuccess = precedingSuccess;
  urlInput.value = url;
  urlInput.removeAttribute('aria-invalid');
  urlInput.blur();
  window.clipPocketNativeResult('working', '');
  try {
    window.ClipPocketAndroid.download(url, format);
  } catch {
    window.clipPocketNativeResult('error', 'ClipPocket could not start the download. Try reopening the app.');
  }
}

form.addEventListener('submit', (event) => {
  event.preventDefault();
  if (submit.disabled) return;
  const url = cleanSharedLink(urlInput.value);
  if (!url) {
    invalidLink('Paste a YouTube Shorts or TikTok video link first.');
    return;
  }
  if (!/^https?:\/\//i.test(url)) {
    invalidLink('Enter a complete YouTube or TikTok video link.');
    return;
  }

  startDownload(url);
});
