/* File contents are also validated and re-encoded by the server. */
(() => {
  'use strict';
  const dialog = document.getElementById('photoDialog');
  if (!dialog) return;
  const input = document.getElementById('id_photo_upload');
  const preview = document.getElementById('memberPhotoPreview');
  const avatar = document.getElementById('memberPhotoAvatar');
  const video = document.getElementById('photoCamera');
  const capture = document.getElementById('capturePhoto');
  const error = document.getElementById('photoError');
  const status = document.getElementById('photoSaveStatus');
  const start = document.getElementById('startPhotoCamera');
  let stream, objectURL, generation = 0;
  function stopCamera() {
    generation++;
    if (stream) stream.getTracks().forEach(track => track.stop());
    stream = null;
    video.srcObject = null;
    video.hidden = capture.hidden = true;
    start.disabled = false;
  }
  function fallback() { preview.hidden = true; avatar.hidden = false; }
  preview.addEventListener('error', fallback);
  if (preview.src && preview.complete && !preview.naturalWidth) fallback();
  document.getElementById('openPhotoPicker').onclick = () => { error.textContent = ''; dialog.showModal(); };
  document.getElementById('closePhotoDialog').onclick = () => dialog.close();
  dialog.addEventListener('close', stopCamera);
  dialog.addEventListener('cancel', stopCamera);
  window.addEventListener('pagehide', () => { stopCamera(); if (objectURL) URL.revokeObjectURL(objectURL); });
  document.getElementById('choosePhoto').onclick = () => { stopCamera(); input.click(); };
  async function select(file) {
    error.textContent = '';
    if (!file) return;
    let reason = '';
    if (file.size > 5 * 1024 * 1024) reason = 'This photo is too large. Choose an image of 5 MB or less.';
    else if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) reason = 'Choose a JPEG, PNG, or WebP image.';
    const url = reason ? null : URL.createObjectURL(file);
    if (!reason) {
      const test = new Image();
      try {
        test.src = url;
        await test.decode();
        if (test.naturalWidth * test.naturalHeight > 25000000) reason = 'Choose an image under 25 megapixels.';
      } catch (_) { reason = 'This file is not a valid image or is damaged. Choose another photo.'; }
    }
    if (reason) {
      if (url) URL.revokeObjectURL(url);
      input.value = '';
      error.textContent = reason;
      status.textContent = 'No new photo selected.';
      if (objectURL) { URL.revokeObjectURL(objectURL); objectURL = null; }
      if (originalURL) { preview.src = originalURL; preview.hidden = false; avatar.hidden = true; } else fallback();
      return;
    }
    const transfer = new DataTransfer();
    transfer.items.add(file);
    input.files = transfer.files;
    if (objectURL) URL.revokeObjectURL(objectURL);
    objectURL = url;
    preview.src = url;
    preview.hidden = false;
    avatar.hidden = true;
    status.textContent = 'New photo selected. Save the profile to apply it.';
    dialog.close();
  }
  const originalURL = preview.getAttribute('src');
  input.addEventListener('change', () => select(input.files[0]));
  start.onclick = async () => {
    stopCamera();
    error.textContent = '';
    const attempt = generation;
    start.disabled = true;
    try {
      if (!navigator.mediaDevices?.getUserMedia) throw new Error('unavailable');
      const acquired = await navigator.mediaDevices.getUserMedia({video: {facingMode: 'user'}, audio: false});
      if (!dialog.open || generation !== attempt) { acquired.getTracks().forEach(track => track.stop()); return; }
      stream = acquired;
      video.srcObject = stream;
      video.hidden = false;
      await video.play();
      capture.hidden = false;
    } catch (_) {
      stopCamera();
      error.textContent = 'Camera unavailable. Allow camera access on an HTTPS connection, or select a photo from your device.';
    }
  };
  capture.onclick = () => {
    if (!video.videoWidth) { error.textContent = 'The camera is not ready yet. Please try again.'; return; }
    const canvas = document.createElement('canvas');
    const scale = Math.min(1, 1200 / Math.max(video.videoWidth, video.videoHeight));
    canvas.width = Math.round(video.videoWidth * scale);
    canvas.height = Math.round(video.videoHeight * scale);
    canvas.getContext('2d').drawImage(video, 0, 0, canvas.width, canvas.height);
    canvas.toBlob(blob => {
      if (blob && dialog.open) select(new File([blob], 'camera-photo.jpg', {type: 'image/jpeg'}));
      else if (!blob) error.textContent = 'Unable to capture this picture. Please try again.';
    }, 'image/jpeg', 0.9);
  };
})();
