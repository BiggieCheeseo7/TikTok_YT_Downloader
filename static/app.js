const form = document.querySelector('#download-form');
const urlInput = document.querySelector('#video-url');
const paste = document.querySelector('#paste');
const submit = document.querySelector('#download');
const submitLabel = document.querySelector('#download-label');
const status = document.querySelector('#status');
const statusText = document.querySelector('#status-text');
const saveAgain = document.querySelector('#save-again');
const install = document.querySelector('#install');
const installHelp = document.querySelector('#install-help');
const installInstructions = document.querySelector('#install-instructions');

let installPrompt;
let downloadUrl;

function showStatus(message, kind) {
  status.hidden = false;
  status.dataset.kind = kind;
  statusText.textContent = message;
  saveAgain.hidden = kind !== 'success';
}

function clearStatus() {
  status.hidden = true;
  statusText.textContent = '';
  urlInput.removeAttribute('aria-invalid');
}

function cleanSharedLink(text) {
  const value = text.trim();
  return (value.match(/https?:\/\/[^\s<>"“”]+/i)?.[0] ?? value).replace(/[),.;!?\]}]+$/, '');
}

function loadSharedLink() {
  const sharedLink = new URLSearchParams(window.location.hash.slice(1)).get('share');
  if (sharedLink === null) return;

  urlInput.value = cleanSharedLink(sharedLink);
  history.replaceState(null, '', window.location.pathname + window.location.search);
  clearStatus();
}

loadSharedLink();
window.addEventListener('hashchange', loadSharedLink);

urlInput.addEventListener('input', clearStatus);
urlInput.addEventListener('paste', (event) => {
  const value = event.clipboardData?.getData('text');
  if (!value || urlInput.selectionStart !== 0 || urlInput.selectionEnd !== urlInput.value.length) return;

  event.preventDefault();
  urlInput.value = cleanSharedLink(value);
  clearStatus();
});

paste.addEventListener('click', async () => {
  try {
    const value = await navigator.clipboard.readText();
    if (!value.trim()) {
      showStatus('Your clipboard is empty. Copy a video link first.', 'notice');
    } else {
      urlInput.value = cleanSharedLink(value);
      clearStatus();
    }
  } catch {
    showStatus('Touch and hold the video link field, then choose Paste.', 'notice');
  }
  urlInput.focus();
});

function suggestedFilename(response, format) {
  const disposition = response.headers.get('Content-Disposition') || '';
  const encoded = disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
  let name = disposition.match(/filename="([^"]+)"/i)?.[1]
    || disposition.match(/filename=([^;]+)/i)?.[1];
  if (encoded) {
    try {
      name = decodeURIComponent(encoded);
    } catch {
      // Fall back to the plain filename when the extended value is malformed.
    }
  }
  return name?.trim().replace(/[\\/\x00-\x1f]/g, '_') || `clip.${format}`;
}

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  if (submit.disabled) return;
  const url = cleanSharedLink(urlInput.value);
  if (!url) {
    urlInput.setAttribute('aria-invalid', 'true');
    showStatus('Paste a YouTube Shorts or TikTok video link first.', 'error');
    urlInput.focus();
    return;
  }
  if (!/^https?:\/\//i.test(url)) {
    urlInput.setAttribute('aria-invalid', 'true');
    showStatus('Enter a complete YouTube or TikTok video link.', 'error');
    urlInput.focus();
    return;
  }

  const format = new FormData(form).get('format');
  urlInput.value = url;
  urlInput.removeAttribute('aria-invalid');
  submit.disabled = true;
  paste.disabled = true;
  urlInput.readOnly = true;
  form.querySelector('fieldset').disabled = true;
  submitLabel.textContent = 'Preparing download…';
  showStatus('Preparing your clip. Keep this tab open.', 'working');
  try {
    const response = await fetch('/api/download', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url, format }),
    });
    if (!response.ok) {
      const details = await response.json().catch(() => null);
      if (response.status === 400) urlInput.setAttribute('aria-invalid', 'true');
      showStatus(details?.error || 'The download could not finish. Try again in a moment.', 'error');
      return;
    }
    if (!response.headers.has('Content-Disposition')) {
      showStatus('The server did not return a file. Try again in a moment.', 'error');
      return;
    }
    const file = await response.blob();
    if (!file.size) {
      showStatus('The server returned an empty file. Try another link.', 'error');
      return;
    }
    if (downloadUrl) URL.revokeObjectURL(downloadUrl);
    downloadUrl = URL.createObjectURL(file);
    saveAgain.href = downloadUrl;
    saveAgain.download = suggestedFilename(response, format);
    showStatus('Your file is ready. Check your browser’s Downloads.', 'success');
    saveAgain.click();
  } catch {
    showStatus('The connection dropped. Check your connection and try again.', 'error');
  } finally {
    submit.disabled = false;
    paste.disabled = false;
    urlInput.readOnly = false;
    form.querySelector('fieldset').disabled = false;
    submitLabel.textContent = 'Download';
  }
});

window.addEventListener('beforeinstallprompt', (event) => {
  event.preventDefault();
  installPrompt = event;
});

function showInstalledState() {
  install.hidden = true;
  installPrompt = null;
}

if (window.matchMedia('(display-mode: standalone)').matches) showInstalledState();
window.addEventListener('appinstalled', showInstalledState);

install.addEventListener('click', async () => {
  if (installPrompt) {
    const prompt = installPrompt;
    installPrompt = null;
    try {
      await prompt.prompt();
      return;
    } catch {
      // Keep the browser-specific instructions available if prompting fails.
    }
  }
  installInstructions.textContent = window.isSecureContext
    ? 'Open your browser menu and choose Add to Home screen or Install app.'
    : 'Open ClipPocket over HTTPS to install it. You can still use this page in your browser.';
  installHelp.showModal();
});

if ('serviceWorker' in navigator && window.isSecureContext) {
  navigator.serviceWorker.register('/sw.js').catch(() => {
    // Downloads still work when the browser prevents installation.
  });
}
