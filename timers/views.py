from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.db.models import F
from django.views.decorators.cache import never_cache
from django.shortcuts import render, redirect
from notifications import realtime
from django.urls import reverse_lazy
from django.views.generic import ListView, CreateView, UpdateView, DeleteView, DetailView
from django.contrib.auth.mixins import LoginRequiredMixin
from .models import Timer, SpotifyAccount
from .forms import TimerForm

class TimerListView(LoginRequiredMixin, ListView):
    model = Timer
    template_name = 'timers/timer_list.html'
    context_object_name = 'timers'

    def get_queryset(self):
        timers = Timer.objects.filter(user=self.request.user).order_by("-created_at")
        now = timezone.now()
        for timer in timers:
            timer.sync_state(save=False, now=now)
        return timers

class TimerCreateView(LoginRequiredMixin, CreateView):
    model = Timer
    form_class = TimerForm
    template_name = 'timers/timer_form.html'
    success_url = reverse_lazy('timers:list')

    def form_valid(self, form):
        form.instance.user = self.request.user
        return super().form_valid(form)

class TimerUpdateView(LoginRequiredMixin, UpdateView):
    model = Timer
    form_class = TimerForm
    template_name = 'timers/timer_form.html'
    success_url = reverse_lazy('timers:list')

    def get_queryset(self):
        return Timer.objects.filter(user=self.request.user)

class TimerDeleteView(LoginRequiredMixin, DeleteView):
    model = Timer
    template_name = 'timers/timer_confirm_delete.html'
    success_url = reverse_lazy('timers:list')

    def get_queryset(self):
        return Timer.objects.filter(user=self.request.user)

class TimerRunView(LoginRequiredMixin, DetailView):
    model = Timer
    template_name = 'timers/timer_run.html'
    context_object_name = 'timer'

    def get_queryset(self):
        return Timer.objects.filter(user=self.request.user)

    def get_object(self, queryset=None):
        obj = super().get_object(queryset)
        obj.sync_state(save=False)
        return obj

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['spotify_configured'] = spotify_client.is_configured()
        context['available_timers'] = Timer.objects.filter(user=self.request.user).order_by('name', 'pk')
        return context

from django.contrib.staticfiles import finders
from django.http import FileResponse, JsonResponse
from django.templatetags.static import static
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_GET, require_POST, require_safe
from django.utils import timezone
import json


@require_safe
def timer_logo(request):
    """Serve the fixed logo from the receiver origin, including for signed-out TVs."""
    name = "crm/img/checkmat200x200.png"
    path = finders.find(name)
    if path:
        try:
            return FileResponse(open(path, "rb"), content_type="image/png")
        except OSError:
            pass
    # Some deployments keep only collected static assets on a separate server.
    return redirect(static(name))


@require_GET
@never_cache
def timer_clock(request):
    # A Cast receiver has no login cookie. This route exposes only UTC time.
    received = timezone.now()
    return JsonResponse({"server_received_at": received.isoformat(), "server_time": timezone.now().isoformat()})


@login_required
@require_GET
@never_cache
def active_timer_state(request):
    received_at = timezone.now()
    candidates = Timer.objects.filter(user=request.user, status__in=["RUNNING", "PAUSED"]).order_by("pk")
    for timer in candidates:
        timer.sync_state(save=False, now=received_at)
        if timer.status != "DONE":
            return JsonResponse(dict(timer.to_dict(), active=True, server_received_at=received_at.isoformat()))
    return JsonResponse({"active": False, "server_received_at": received_at.isoformat(),
                         "server_time": timezone.now().isoformat()})


@login_required
@require_GET
@never_cache
def timer_state(request, pk):
    received_at = timezone.now()
    try:
        timer = Timer.objects.get(pk=pk, user=request.user)
    except Timer.DoesNotExist:
        return JsonResponse({"error": "Timer not found"}, status=404)
    timer.sync_state(save=False)
    return JsonResponse(dict(timer.to_dict(), server_received_at=received_at.isoformat()))


@login_required
@require_POST
def timer_action(request, pk):
    received_at = timezone.now()
    with transaction.atomic():
        # Serialize switches across all timers of this user, even when none is active.
        if connection.vendor == "sqlite":
            # SQLite has no SELECT FOR UPDATE. Acquire the writer before reading.
            Timer.objects.filter(pk=pk, user=request.user).update(revision=F("revision"))
        else:
            get_user_model().objects.select_for_update().get(pk=request.user.pk)
        result = _apply_action(request, pk)
    # Timestamp after post-commit publishing, which can take seconds.
    if isinstance(result, JsonResponse):
        data = json.loads(result.content)
        status = result.status_code
    else:
        data = result.to_dict()
        status = 200
    data.update(server_received_at=received_at.isoformat(), server_time=timezone.now().isoformat())
    return JsonResponse(data, status=status, headers={"Cache-Control": "no-store"})


def _save_command(timer):
    timer.revision += 1
    timer.save(update_fields=[
        "status", "current_round", "current_state", "time_remaining", "last_started_at",
        "paused_fraction_ms", "revision", "updated_at",
    ])
    payload = timer.to_dict()
    transaction.on_commit(lambda: realtime.publish_timer_update(timer.user_id, payload), robust=True)


def _apply_action(request, pk):
    try:
        timer = Timer.objects.select_for_update().get(pk=pk, user=request.user)
    except Timer.DoesNotExist:
        return JsonResponse({"error": "Timer not found"}, status=404)
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, TypeError, UnicodeDecodeError):
        data = request.POST
    if not hasattr(data, "get"):
        return JsonResponse({"error": "Invalid request body."}, status=400)

    action = data.get("action")
    if action not in ("start", "pause", "reset", "complete"):
        return JsonResponse({"error": "Invalid or missing action."}, status=400)

    if data.get("revision", timer.revision) != timer.revision:
        return JsonResponse({"error": "Timer changed. Review the current state and try again."}, status=409)

    now = timezone.now()
    timer.sync_state(save=False, now=now)
    if action == "complete":
        if timer.status == "READY":
            return JsonResponse(timer.to_dict())
        if timer.status != "DONE":
            return JsonResponse({"error": "This workout has not finished."}, status=409)
        action = "reset"
        data = dict(data, confirmed_reset=True)

    if action == "start":
        other_timers = list(
            Timer.objects.select_for_update().filter(user=request.user, status__in=["RUNNING", "PAUSED"])
            .exclude(pk=timer.pk)
            .order_by("pk")
        )
        for other in other_timers:
            other.sync_state(save=False, now=now)
        other_timers = [other for other in other_timers if other.status != "DONE"]
        other_ids = [other.pk for other in other_timers]
        revisions = [other.revision for other in other_timers]
        if other_ids and (data.get("confirmed_reset_timer_ids") != other_ids
                          or data.get("confirmed_revisions", revisions) != revisions):
            return JsonResponse({
                "confirmation_required": True,
                "message": "Starting this timer will reset these active timers and erase their progress: "
                           + ", ".join(other.name for other in other_timers) + ". Continue?",
                "confirmation": {"confirmed_reset_timer_ids": other_ids, "confirmed_revisions": revisions},
            }, status=409)
        for other in other_timers:
            other.status = "READY"
            other.time_remaining = other.duration
            other.current_round = 1
            other.current_state = "WORK"
            other.last_started_at = None
            other.paused_fraction_ms = 0
            _save_command(other)

        if timer.status in ("READY", "DONE"):
            timer.status = "RUNNING"
            timer.current_round = 1
            timer.current_state = "WORK"
            timer.time_remaining = timer.duration
            timer.last_started_at = now
            timer.paused_fraction_ms = 0
        elif timer.status == "PAUSED":
            timer.status = "RUNNING"
            timer.last_started_at = now - timezone.timedelta(milliseconds=timer.paused_fraction_ms)
            timer.paused_fraction_ms = 0

    elif action == "pause":
        if timer.status == "RUNNING":
            _, _, _, remaining = timer.get_current_timer_state(now)
            timer.paused_fraction_ms = (now - timer.last_started_at).microseconds // 1000
            timer.status = "PAUSED"
            timer.time_remaining = remaining
            timer.last_started_at = None

    elif action == "reset":
        if timer.status in ("RUNNING", "PAUSED") and data.get("confirmed_reset") is not True:
            return JsonResponse({
                "confirmation_required": True,
                "message": "Reset this timer? Current workout progress will be lost.",
                "confirmation": {"confirmed_reset": True},
            }, status=409)
        timer.status = "READY"
        timer.current_round = 1
        timer.current_state = "WORK"
        timer.time_remaining = timer.duration
        timer.last_started_at = None

        timer.paused_fraction_ms = 0

    _save_command(timer)
    return timer


# =============================================================================
# Spotify integration: OAuth connect flow + playlist/device/playback controls
# =============================================================================
import secrets

from django.contrib import messages
from django.utils import timezone as tz

from . import spotify_client
from .spotify_client import SpotifyPlaybackError


@login_required
def spotify_connect(request):
    if not spotify_client.is_configured():
        messages.error(request, "Spotify integration is not configured. Contact an administrator.")
        return redirect('timers:list')

    state = secrets.token_urlsafe(24)
    request.session['spotify_oauth_state'] = state
    request.session['spotify_return_to'] = request.GET.get('next') or reverse_lazy('timers:list')
    return redirect(spotify_client.build_authorize_url(state))


@login_required
def spotify_callback(request):
    return_to = request.session.pop('spotify_return_to', None) or reverse_lazy('timers:list')
    expected_state = request.session.pop('spotify_oauth_state', None)
    error = request.GET.get('error')
    code = request.GET.get('code')
    state = request.GET.get('state')

    if error:
        messages.error(request, f"Spotify authorization was cancelled: {error}")
        return redirect(return_to)

    if not code or not state or state != expected_state:
        messages.error(request, "Spotify authorization failed (invalid state). Please try again.")
        return redirect(return_to)

    try:
        tokens = spotify_client.exchange_code_for_tokens(code)
        account, _ = SpotifyAccount.objects.get_or_create(user=request.user, defaults={
            'access_token': '',
            'refresh_token': '',
            'expires_at': tz.now(),
        })
        account.access_token = tokens['access_token']
        account.refresh_token = tokens.get('refresh_token') or account.refresh_token
        account.expires_at = tz.now() + tz.timedelta(seconds=tokens.get('expires_in', 3600))

        profile = spotify_client.get_current_user(account)
        account.spotify_user_id = profile.get('id', '')
        account.display_name = profile.get('display_name') or profile.get('id', '')
        account.save()

        messages.success(request, f"Connected to Spotify as {account.display_name}.")
    except Exception as exc:
        messages.error(request, f"Could not connect to Spotify: {exc}")

    return redirect(return_to)


@login_required
def spotify_disconnect(request):
    SpotifyAccount.objects.filter(user=request.user).delete()
    messages.success(request, "Disconnected your Spotify account.")
    return redirect(request.GET.get('next') or 'timers:list')


@login_required
def spotify_status(request):
    account = SpotifyAccount.objects.filter(user=request.user).first()
    if not account:
        return JsonResponse({'connected': False, 'configured': spotify_client.is_configured()})
    return JsonResponse({
        'connected': True,
        'configured': True,
        'display_name': account.display_name,
        'last_playlist_uri': account.last_playlist_uri,
    })


@login_required
def spotify_playlists(request):
    account = SpotifyAccount.objects.filter(user=request.user).first()
    if not account:
        return JsonResponse({'error': 'Spotify account not connected'}, status=400)
    try:
        playlists = spotify_client.get_playlists(account)
        return JsonResponse({'playlists': playlists})
    except Exception as exc:
        return JsonResponse({'error': str(exc)}, status=502)


@login_required
@require_POST
@never_cache
def spotify_player_token(request):
    """Give the browser player only the signed-in user's short-lived token."""
    account = SpotifyAccount.objects.filter(user=request.user).first()
    if not account:
        return JsonResponse({'error': 'Spotify account not connected'}, status=400)
    try:
        token = spotify_client.ensure_valid_token(account)
    except Exception:
        return JsonResponse({'error': 'Reconnect Spotify to restore playback.'}, status=502)
    return JsonResponse({'access_token': token})


@login_required
@require_POST
def spotify_control(request):
    account = SpotifyAccount.objects.filter(user=request.user).first()
    if not account:
        return JsonResponse({'error': 'Spotify account not connected'}, status=400)

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, TypeError):
        data = request.POST

    action = data.get('action')
    playlist_uri = data.get('playlist_uri')
    device_id = data.get('device_id')

    if action not in ('play', 'resume', 'pause', 'stop', 'next', 'previous', 'shuffle', 'repeat', 'seek', 'volume'):
        return JsonResponse({'error': 'Invalid or missing action'}, status=400)

    if action == 'shuffle' and not isinstance(data.get('state'), bool):
        return JsonResponse({'error': 'Shuffle state must be a boolean'}, status=400)
    if action == 'repeat' and data.get('state') not in ('off', 'context', 'track'):
        return JsonResponse({'error': 'Invalid repeat mode'}, status=400)
    if action == 'seek':
        position = data.get('position_ms')
        if isinstance(position, bool) or not isinstance(position, int) or position < 0:
            return JsonResponse({'error': 'Seek position must be a nonnegative integer'}, status=400)
    if action == 'volume':
        volume = data.get('volume_percent')
        if type(volume) is not int or not 0 <= volume <= 100:
            return JsonResponse({'error': 'Volume must be an integer between 0 and 100'}, status=400)

    if not isinstance(device_id, str) or not device_id.strip():
        return JsonResponse({'error': 'Local Spotify player is not ready'}, status=400)
    if playlist_uri:
        account.last_playlist_uri = playlist_uri
        account.save(update_fields=['last_playlist_uri', 'updated_at'])

    try:
        if action == 'play':
            spotify_client.start_playback(account, playlist_uri=playlist_uri or account.last_playlist_uri, device_id=device_id)
        elif action == 'resume':
            # Omit context_uri so Spotify retains the current track and position.
            spotify_client.start_playback(account, device_id=device_id)
        elif action in ('pause', 'stop'):
            spotify_client.pause_playback(account, device_id=device_id)
        elif action == 'next':
            spotify_client.next_track(account, device_id=device_id)
        elif action == 'previous':
            spotify_client.previous_track(account, device_id=device_id)
        elif action == 'shuffle':
            spotify_client.set_shuffle(account, data['state'], device_id=device_id)
        elif action == 'repeat':
            spotify_client.set_repeat(account, data['state'], device_id=device_id)
        elif action == 'seek':
            spotify_client.seek_playback(account, data['position_ms'], device_id=device_id)
        elif action == 'volume':
            spotify_client.set_volume(account, volume, device_id=device_id)
    except SpotifyPlaybackError as exc:
        return JsonResponse({'error': str(exc)}, status=409)
    except Exception as exc:
        return JsonResponse({'error': str(exc)}, status=502)

    return JsonResponse({'status': 'ok', 'action': action})


@login_required
def spotify_playback_state(request):
    account = SpotifyAccount.objects.filter(user=request.user).first()
    if not account:
        return JsonResponse({'error': 'Spotify account not connected'}, status=400)
    try:
        return JsonResponse(spotify_client.get_playback_state(account))
    except Exception as exc:
        return JsonResponse({'error': str(exc)}, status=502)
