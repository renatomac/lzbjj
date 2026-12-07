(() => {
    let checks = 0;
    async function refresh() {
        try {
            const response = await fetch(location.pathname + '?format=json', {credentials: 'same-origin', cache: 'no-store'});
            if (!response.ok) return;
            const result = await response.json();
            document.getElementById('payment-status').textContent = result.message;
            if (['settled', 'declined', 'voided', 'review', 'held'].includes(result.state)) return;
        } catch (_) { /* Keep the last truthful state and the manual refresh link. */ }
        checks += 1;
        if (checks < 8) setTimeout(refresh, Math.min(30000, 2000 * 2 ** checks));
    }
    setTimeout(refresh, 2000);
})();
