document.getElementById('copy-payment-link')?.addEventListener('click', async () => {
  const field = document.getElementById('payment-link');
  const status = document.getElementById('copy-status');
  try {
    await navigator.clipboard.writeText(field.value);
    status.textContent = 'Payment link copied.';
  } catch {
    field.focus(); field.select();
    status.textContent = 'Copy the selected link using Ctrl+C or Command+C.';
  }
});
