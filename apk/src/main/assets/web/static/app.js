const form = document.querySelector('#download-form');
const urlInput = document.querySelector('#video-url');
const paste = document.querySelector('#paste');
const submit = document.querySelector('#download');
const submitLabel = document.querySelector('#download-label');
const formatOptions = form.querySelector('fieldset');
const statusPanel = document.querySelector('#status');
const statusText = document.querySelector('#status-text');

const downloadMessages = {
  working: 'Preparing your clip. Keep ClipPocket open.',
  success: 'Saved to Downloads.',
  error: 'The download could not finish. Try again.',
};
let pendingSharedLink = '';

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

function setBusy(busy) {
  submit.disabled = busy;
  paste.disabled = busy;
  urlInput.readOnly = busy;
  formatOptions.disabled = busy;
  submitLabel.textContent = busy ? 'Preparing download…' : 'Download';
}

window.clipPocketReceiveShare = (text) => {
  if (typeof text !== 'string') return;
  const url = cleanSharedLink(text);
  if (!url) return;
  if (submit.disabled) {
    pendingSharedLink = url;
    return;
  }
  urlInput.value = url;
  clearStatus();
};

window.clipPocketNativeResult = (kind, message) => {
  if (!Object.hasOwn(downloadMessages, kind)) return;
  const working = kind === 'working';
  setBusy(working);
  if (!working && pendingSharedLink) {
    urlInput.value = pendingSharedLink;
    pendingSharedLink = '';
  }
  showStatus(typeof message === 'string' && message.trim() ? message : downloadMessages[kind], kind);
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
      window.clipPocketReceiveShare(value);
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

  const format = new FormData(form).get('format');
  urlInput.value = url;
  urlInput.removeAttribute('aria-invalid');
  urlInput.blur();
  setBusy(true);
  showStatus(downloadMessages.working, 'working');
  try {
    window.ClipPocketAndroid.download(url, format);
  } catch {
    window.clipPocketNativeResult('error', 'ClipPocket could not start the download. Try reopening the app.');
  }
});
