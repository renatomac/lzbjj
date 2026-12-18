const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const test = require('node:test');
const html = fs.readFileSync(__dirname + '/templates/timers/timer_run.html', 'utf8');
const source = html.split('<!-- Spotify Playlist & Playback Controls -->')[1].split('<script>')[1].split('</script>')[0];
const tick = () => new Promise(resolve => setImmediate(resolve));

test('Spotify waits for this tab and ignores remote playback and saved devices', async () => {
    const events = {}, sdk = {}, elements = {}, commands = [];
    function element(id) {
        return elements[id] ??= {
            style: { setProperty() {}, removeProperty() {} },
            classList: { contains() {}, add() {}, remove() {}, toggle() {} },
            dataset: {}, querySelector: element, getAttribute() {}, setAttribute() {},
            addEventListener(name, fn) { events[id + name] = fn; },
            appendChild() {}
        };
    }
    const window = { addEventListener(name, fn) { events[name] = fn; } };
    const document = {
        ...window, getElementById: element, createElement: element,
        querySelector: () => ({ value: 'csrf' }),
        head: { appendChild() { window.onSpotifyWebPlaybackSDKReady(); } }
    };
    const Spotify = { Player: class {
        addListener(name, fn) { sdk[name] = fn; }
        async connect() { return true; }
        async activateElement() {}
    }};
    async function fetch(url, options) {
        let data = {};
        if (url.includes('spotify_status')) data = { connected: true, last_device_id: 'remote' };
        if (url.includes('spotify_playlists')) data = { playlists: [] };
        if (url.includes('spotify_playback_state')) {
            data = { device_id: 'remote', active: true, is_playing: true, track_name: 'Remote song' };
        }
        if (url.includes('spotify_control')) commands.push(JSON.parse(options.body));
        return { ok: true, json: async () => data };
    }
    vm.runInNewContext(source, { window, document, Spotify, fetch, performance,
        setInterval() {}, MutationObserver: class { observe() {} } });
    events.DOMContentLoaded();
    await tick();
    const start = () => events['timer-status-change']({ detail: {
        status: 'RUNNING', current_round: 1, current_state: 'WORK'
    }});
    sdk.ready({ device_id: 'first' });
    await tick();
    assert.doesNotMatch(element('spotifyTrackInfo').textContent, /Remote song/);
    assert.equal(element('spotifyVolume').disabled, true);
    sdk.not_ready({ device_id: 'first' });
    start();
    assert.equal(commands.length, 0);
    sdk.ready({ device_id: 'local' });
    await tick();
    events['timer-status-change']({ detail: { status: 'PAUSED' } });
    await tick();
    assert.deepEqual(commands, [
        { action: 'play', device_id: 'local' },
        { action: 'pause', device_id: 'local' }
    ]);
});
