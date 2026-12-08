from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import User
from .layanan import (peta_status, tandai_aktif, tandai_dibaca_pribadi, inisial, kontak_boleh, nama_tampil, pesan_json, periksa_kiriman, sinkron_grup_ruang,
                      susun_daftar, pesan_grup_terlihat, EKSTENSI_GAMBAR)
from .models import AnggotaGrup, Grup, Percakapan, PesanGrup, PesanPribadi

import datetime
import mimetypes
import os


def _ajax(request):
    return request.headers.get('X-Requested-With') == 'XMLHttpRequest'


def _render_ruang(request, aktif=None, panel=None, pesan=None):
    user = request.user
    data = {'daftar': susun_daftar(user, aktif), 'aktif': aktif, 'panel': panel, 'pesan': pesan or [], 'saya': user.id}
    data['waktu_server'] = timezone.now().isoformat()
    return render(request, 'pesan/ruang.html', {'data': data, 'ada_panel': panel is not None, 'panel': panel})


def _sejak(request):
    from django.utils.dateparse import parse_datetime
    dt = parse_datetime((request.GET.get('sejak') or '').replace(' ', '+'))
    return dt if dt and timezone.is_aware(dt) else timezone.now() - datetime.timedelta(minutes=2)


@login_required
def daftar_percakapan(request):
    sinkron_grup_ruang(request.user)
    return _render_ruang(request)


@login_required
def daftar_json(request):
    tandai_aktif(request.user)
    return JsonResponse({'daftar': susun_daftar(request.user, request.GET.get('aktif') or None)})


@login_required
def pilih_kontak(request):
    kontak = list(kontak_boleh(request.user).order_by('role', 'first_name', 'username'))
    return render(request, 'pesan/pilih_kontak.html', {'kontak_list': kontak})


# ------------------------------------------------------------------ chat pribadi

def _percakapan_dengan(request, user_id):
    lawan = get_object_or_404(User, id=user_id)
    if not kontak_boleh(request.user).filter(id=lawan.id).exists():
        return lawan, None
    return lawan, Percakapan.get_or_create_antara(request.user, lawan)


def _panel_pribadi(lawan, percakapan):
    return {'jenis': 'pribadi', 'nama': nama_tampil(lawan), 'inisial': inisial(nama_tampil(lawan)),
            'warna': lawan.id % 8, 'sub': lawan.get_role_display() if hasattr(lawan, 'get_role_display') else lawan.role,
            'kirim': request_url('pesan:chat', lawan.id), 'baru': request_url('pesan:chat_baru', lawan.id),
            'info': '', 'hapus': request_url('pesan:hapus_pesan', 'pribadi', 0),
            'bersihkan': request_url('pesan:bersihkan', 'pribadi', lawan.id)}


def request_url(nama, *args):
    from django.urls import reverse
    return reverse(nama, args=list(args))


@login_required
def buka_chat(request, user_id):
    user = request.user
    lawan, percakapan = _percakapan_dengan(request, user_id)
    if percakapan is None:
        messages.error(request, 'Siswa hanya dapat mengirim pesan ke guru dan teman sekelas.' if user.role == 'siswa'
                       else 'Kontak ini tidak dapat dihubungi.')
        return redirect('pesan:daftar')

    if request.method == 'POST':
        isi, berkas, galat = periksa_kiriman(request.POST, request.FILES)
        if galat:
            if _ajax(request):
                return JsonResponse({'ok': False, 'galat': galat}, status=400)
            messages.error(request, galat)
            return redirect('pesan:chat', user_id=lawan.id)
        m = PesanPribadi.objects.create(percakapan=percakapan, pengirim=user, isi=isi or '',
                                        lampiran=berkas or None, nama_lampiran=(berkas.name[:150] if berkas else ''))
        percakapan.save()
        if _ajax(request):
            return JsonResponse({'ok': True, 'pesan': [pesan_json(m, user, 'pribadi', aktif_lawan=lawan.terakhir_aktif)]})
        return redirect('pesan:chat', user_id=lawan.id)

    sinkron_grup_ruang(user)
    tandai_dibaca_pribadi(percakapan, user)
    pesan = [pesan_json(m, user, 'pribadi', aktif_lawan=lawan.terakhir_aktif) for m in percakapan.pesan_terlihat(user).select_related('pengirim')]
    return _render_ruang(request, aktif=f'p{lawan.id}', panel=_panel_pribadi(lawan, percakapan), pesan=pesan)


@login_required
def chat_baru(request, user_id):
    lawan, percakapan = _percakapan_dengan(request, user_id)
    if percakapan is None:
        raise Http404
    try:
        setelah = int(request.GET.get('setelah', 0))
    except ValueError:
        setelah = 0
    sejak, sekarang = _sejak(request), timezone.now()
    terlihat = percakapan.pesan_terlihat(request.user)
    tandai_aktif(request.user)
    hasil = [pesan_json(m, request.user, 'pribadi', aktif_lawan=lawan.terakhir_aktif) for m in terlihat.filter(id__gt=setelah).select_related('pengirim')]
    dihapus = list(terlihat.filter(dihapus=True, dihapus_pada__gt=sejak, id__lte=setelah).values_list('id', flat=True))
    tandai_dibaca_pribadi(percakapan, request.user)
    return JsonResponse({'pesan': hasil, 'dihapus': dihapus, 'waktu': sekarang.isoformat(),
                         'status': peta_status(request.user, 'pribadi', percakapan.pesan_terlihat(request.user),
                                               aktif_lawan=lawan.terakhir_aktif)})


# ------------------------------------------------------------------ grup

def _anggota_atau_404(request, grup_id):
    return get_object_or_404(AnggotaGrup.objects.select_related('grup'), grup_id=grup_id, user=request.user)


def _panel_grup(grup, anggota_saya):
    nama_anggota = [nama_tampil(a.user) for a in grup.anggota.select_related('user')]
    sub = ', '.join(nama_anggota[:4]) + (f' +{len(nama_anggota) - 4}' if len(nama_anggota) > 4 else '')
    return {'jenis': 'grup', 'nama': grup.nama, 'inisial': inisial(grup.nama), 'warna': grup.id % 8, 'sub': sub,
            'kirim': request_url('pesan:grup', grup.id), 'baru': request_url('pesan:grup_baru_pesan', grup.id),
            'info': request_url('pesan:grup_info', grup.id), 'hapus': request_url('pesan:hapus_pesan', 'grup', 0),
            'bersihkan': request_url('pesan:bersihkan', 'grup', grup.id)}


@login_required
def grup_chat(request, grup_id):
    user = request.user
    saya = _anggota_atau_404(request, grup_id)
    grup = saya.grup
    if request.method == 'POST':
        isi, berkas, galat = periksa_kiriman(request.POST, request.FILES)
        if galat:
            if _ajax(request):
                return JsonResponse({'ok': False, 'galat': galat}, status=400)
            messages.error(request, galat)
            return redirect('pesan:grup', grup_id=grup.id)
        m = PesanGrup.objects.create(grup=grup, pengirim=user, isi=isi or '', lampiran=berkas or None,
                                     nama_lampiran=(berkas.name[:150] if berkas else ''))
        grup.save()
        AnggotaGrup.objects.filter(pk=saya.pk).update(terakhir_dibaca=timezone.now())
        if _ajax(request):
            return JsonResponse({'ok': True, 'pesan': [pesan_json(m, user, 'grup', admin=saya.admin, anggota=list(grup.anggota.select_related('user')))]})
        return redirect('pesan:grup', grup_id=grup.id)
    sinkron_grup_ruang(user)
    saya = _anggota_atau_404(request, grup_id)   # keanggotaan bisa berubah oleh sinkronisasi
    AnggotaGrup.objects.filter(pk=saya.pk).update(terakhir_dibaca=timezone.now())
    anggota = list(grup.anggota.select_related('user'))
    pesan = [pesan_json(m, user, 'grup', admin=saya.admin, anggota=anggota) for m in pesan_grup_terlihat(saya).select_related('pengirim')]
    return _render_ruang(request, aktif=f'g{grup.id}', panel=_panel_grup(grup, saya), pesan=pesan)


@login_required
def grup_baru_pesan(request, grup_id):
    saya = _anggota_atau_404(request, grup_id)
    try:
        setelah = int(request.GET.get('setelah', 0))
    except ValueError:
        setelah = 0
    sejak, sekarang = _sejak(request), timezone.now()
    terlihat = pesan_grup_terlihat(saya)
    tandai_aktif(request.user)
    anggota = list(saya.grup.anggota.select_related('user'))
    hasil = [pesan_json(m, request.user, 'grup', admin=saya.admin, anggota=anggota) for m in terlihat.filter(id__gt=setelah).select_related('pengirim')]
    dihapus = list(terlihat.filter(dihapus=True, dihapus_pada__gt=sejak, id__lte=setelah).values_list('id', flat=True))
    AnggotaGrup.objects.filter(pk=saya.pk).update(terakhir_dibaca=timezone.now())
    return JsonResponse({'pesan': hasil, 'dihapus': dihapus, 'waktu': sekarang.isoformat(),
                         'status': peta_status(request.user, 'grup', terlihat, anggota)})


@login_required
def grup_baru(request):
    user = request.user
    kontak = list(kontak_boleh(user).order_by('role', 'first_name', 'username'))
    nilai = {'nama': '', 'dipilih': set()}
    if request.method == 'POST':
        nama = request.POST.get('nama', '').strip()[:80]
        boleh = {k.id: k for k in kontak}
        dipilih = [int(x) for x in request.POST.getlist('anggota') if x.isdigit() and int(x) in boleh]
        nilai = {'nama': nama, 'dipilih': set(dipilih)}
        if not nama:
            messages.error(request, 'Nama grup wajib diisi.')
        elif not dipilih:
            messages.error(request, 'Pilih minimal satu anggota.')
        else:
            grup = Grup.objects.create(nama=nama, dibuat_oleh=user, sekolah_id=user.sekolah_id)
            AnggotaGrup.objects.create(grup=grup, user=user, admin=True)
            for uid in dipilih:
                AnggotaGrup.objects.create(grup=grup, user_id=uid)
            return redirect('pesan:grup', grup_id=grup.id)
    return render(request, 'pesan/grup_baru.html', {'kontak_list': kontak, 'nilai': nilai})


@login_required
def grup_info(request, grup_id):
    user = request.user
    saya = _anggota_atau_404(request, grup_id)
    grup = saya.grup
    if request.method == 'POST':
        aksi = request.POST.get('aksi', '')
        if aksi == 'nama' and saya.admin:
            nama = request.POST.get('nama', '').strip()[:80]
            if nama and not grup.otomatis:
                grup.nama = nama
                grup.save()
                messages.success(request, 'Nama grup diubah.')
        elif aksi == 'tambah' and saya.admin and not grup.otomatis:
            boleh = set(kontak_boleh(user).values_list('id', flat=True))
            ada = set(grup.anggota.values_list('user_id', flat=True))
            tambah = [int(x) for x in request.POST.getlist('anggota') if x.isdigit() and int(x) in boleh and int(x) not in ada]
            for uid in tambah:
                AnggotaGrup.objects.create(grup=grup, user_id=uid)
            if tambah:
                messages.success(request, f'{len(tambah)} anggota ditambahkan.')
        elif aksi == 'keluarkan' and saya.admin and not grup.otomatis:
            target = request.POST.get('user', '')
            if target.isdigit() and int(target) != user.id:
                grup.anggota.filter(user_id=int(target)).delete()
                messages.success(request, 'Anggota dikeluarkan.')
        elif aksi == 'keluar' and not grup.otomatis:
            saya.delete()
            sisa = list(grup.anggota.all())
            if not sisa:
                grup.delete()
            elif not any(a.admin for a in sisa):
                sisa[0].admin = True
                sisa[0].save(update_fields=['admin'])
            messages.success(request, 'Kamu keluar dari grup.')
            return redirect('pesan:daftar')
        return redirect('pesan:grup_info', grup_id=grup.id)
    anggota = list(grup.anggota.select_related('user'))
    ada = {a.user_id for a in anggota}
    calon = [k for k in kontak_boleh(user).order_by('role', 'first_name', 'username') if k.id not in ada]
    return render(request, 'pesan/grup_info.html', {
        'grup': grup, 'saya': saya, 'anggota': [{'a': a, 'nama': nama_tampil(a.user)} for a in anggota], 'calon': calon,
        'bisa_kelola': saya.admin and not grup.otomatis,
    })


# ------------------------------------------------------------------ hapus pesan / hapus chat

@login_required
@require_POST
def hapus_pesan(request, jenis, pesan_id):
    """Hapus satu pesan untuk semua orang (muncul sebagai 'Pesan ini dihapus').
    Boleh: pengirimnya, atau admin grup untuk pesan di grup itu."""
    user = request.user
    if jenis == 'pribadi':
        m = get_object_or_404(PesanPribadi.objects.select_related('percakapan'), id=pesan_id)
        if user.id not in (m.percakapan.peserta_1_id, m.percakapan.peserta_2_id) or m.pengirim_id != user.id:
            raise Http404
    elif jenis == 'grup':
        m = get_object_or_404(PesanGrup, id=pesan_id)
        saya = get_object_or_404(AnggotaGrup, grup_id=m.grup_id, user=user)
        if m.pengirim_id != user.id and not saya.admin:
            raise Http404
    else:
        raise Http404
    if not m.dihapus:
        if m.lampiran:
            m.lampiran.delete(save=False)
        m.isi, m.nama_lampiran, m.lampiran = '', '', None
        m.dihapus, m.dihapus_pada = True, timezone.now()
        m.save()
    return JsonResponse({'ok': True, 'id': m.id})


@login_required
@require_POST
def bersihkan(request, jenis, objek_id):
    """Hapus seluruh riwayat chat, hanya dari tampilan user ini (lawan bicara / anggota lain tetap melihatnya)."""
    user = request.user
    sekarang = timezone.now()
    if jenis == 'pribadi':
        lawan, percakapan = _percakapan_dengan(request, objek_id)
        if percakapan is None:
            raise Http404
        if percakapan.peserta_1_id == user.id:
            percakapan.bersih_1 = sekarang
        else:
            percakapan.bersih_2 = sekarang
        Percakapan.objects.filter(pk=percakapan.pk).update(bersih_1=percakapan.bersih_1, bersih_2=percakapan.bersih_2)
    elif jenis == 'grup':
        saya = _anggota_atau_404(request, objek_id)
        AnggotaGrup.objects.filter(pk=saya.pk).update(bersih_pada=sekarang, terakhir_dibaca=sekarang)
    else:
        raise Http404
    messages.success(request, 'Riwayat chat dihapus dari tampilanmu.')
    return redirect('pesan:daftar')


# ------------------------------------------------------------------ lampiran

@login_required
def lampiran(request, jenis, pesan_id):
    user = request.user
    if jenis == 'pribadi':
        m = get_object_or_404(PesanPribadi.objects.select_related('percakapan'), id=pesan_id)
        if user.id not in (m.percakapan.peserta_1_id, m.percakapan.peserta_2_id):
            raise Http404
    elif jenis == 'grup':
        m = get_object_or_404(PesanGrup, id=pesan_id)
        if not AnggotaGrup.objects.filter(grup_id=m.grup_id, user=user).exists():
            raise Http404
    else:
        raise Http404
    if m.dihapus or not m.lampiran:
        raise Http404
    nama = m.nama_lampiran or os.path.basename(m.lampiran.name)
    ext = os.path.splitext(nama)[1].lower()
    tipe = mimetypes.guess_type(nama)[0] or 'application/octet-stream'
    satu_baris = ext in EKSTENSI_GAMBAR
    resp = FileResponse(m.lampiran.open('rb'), content_type=tipe if satu_baris else 'application/octet-stream',
                        as_attachment=not satu_baris, filename=nama)
    resp['X-Content-Type-Options'] = 'nosniff'
    resp['Cache-Control'] = 'private, max-age=300'
    return resp
