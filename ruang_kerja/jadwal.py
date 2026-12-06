"""Jadwal Pelajaran mingguan: grid per hari dengan sumbu waktu, tampilan per kelas / per guru / seluruh sekolah,
deteksi bentrok (kelas, guru, ruangan) saat menyimpan, dan integrasi ke kalender.

Hak akses: guru mengelola jadwal untuk ruang kerjanya sendiri; kepsek/admin mengelola semua; siswa dan orang tua
hanya melihat jadwal ruang kerja yang diikuti siswa (anak). Semua staf boleh melihat jadwal seluruh sekolah,
karena bentrok hanya bisa dihindari bila jadwal guru lain terlihat.
"""
import datetime
import zlib

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.tenancy import _norm_kelas, dalam_sekolah, sekolah_aktif

from .kalender import NAMA_HARI, _jam, _jam_form, _peran, _siswa_terkait, _staf
from .models import AnggotaRuangKerja, JadwalPelajaran, RuangKerja

MENIT_PX = 1.0          # 1 menit = 1 piksel (satu jam = 60 px)
JAM_AWAL_MIN, JAM_AKHIR_MIN = 7, 15   # rentang minimal yang selalu tampil
JUMLAH_WARNA = 8
HARI_SEKOLAH = list(range(6))


def kunci_kelas(ruang):
    """Dua ruang kerja dianggap kelas yang sama bila FK-nya sama, atau (tanpa FK) teksnya sama setelah dinormalkan."""
    return f'k{ruang.kelas_baru_id}' if ruang.kelas_baru_id else 't' + _norm_kelas(ruang.kelas)


def _nama_guru(user):
    return (user.get_full_name() or user.username) if user else '-'


def _rentang(j):
    return f"{_jam(j.jam_mulai)} - {_jam(j.jam_selesai)}"


def _semua_entri(user):
    """Entri jadwal yang boleh dilihat user (daftar, sudah dievaluasi)."""
    peran = _peran(user)
    if peran in ('penuh', 'guru'):
        with dalam_sekolah(sekolah_aktif()):   # staf melihat jadwal semua guru di sekolahnya
            return list(JadwalPelajaran.objects.select_related('ruang_kerja', 'ruang_kerja__guru', 'ruang_kerja__kelas_baru'))
    siswa = _siswa_terkait(user)
    if not siswa:
        return []
    ids = list(AnggotaRuangKerja.objects.filter(siswa=siswa).values_list('ruang_kerja_id', flat=True))
    return list(JadwalPelajaran.objects.select_related('ruang_kerja', 'ruang_kerja__guru', 'ruang_kerja__kelas_baru')
                .filter(ruang_kerja_id__in=ids))


def _boleh_ubah(user, ruang):
    peran = _peran(user)
    return peran == 'penuh' or (peran == 'guru' and ruang.guru_id == user.id)


def _warna(mapel):
    return zlib.crc32((mapel or '').strip().lower().encode('utf-8')) % JUMLAH_WARNA


def _susun_lajur(daftar):
    """Beri tiap entri nomor lajur dan jumlah lajur kelompoknya (entri yang saling tumpang tindih berdampingan)."""
    daftar.sort(key=lambda b: (b['mulai'], b['selesai']))
    kelompok, akhir_kelompok = [], -1
    for b in daftar:
        if kelompok and b['mulai'] >= akhir_kelompok:
            _tutup(kelompok)
            kelompok = []
        if not kelompok:
            akhir_kelompok = b['selesai']
        else:
            akhir_kelompok = max(akhir_kelompok, b['selesai'])
        kelompok.append(b)
        pakai = {x['lajur'] for x in kelompok[:-1] if x['selesai'] > b['mulai']}
        b['lajur'] = next(i for i in range(len(kelompok) + 1) if i not in pakai)
    if kelompok:
        _tutup(kelompok)


def _tutup(kelompok):
    n = max(b['lajur'] for b in kelompok) + 1
    for b in kelompok:
        b['jumlah_lajur'] = n


def _menit(t):
    return t.hour * 60 + t.minute


def _opsi(user, entri):
    """Pilihan tampilan untuk staf: (nilai, label) dikelompokkan."""
    with dalam_sekolah(sekolah_aktif()):
        ruang = list(RuangKerja.objects.select_related('guru', 'kelas_baru'))
    kelas = {}
    for r in ruang:
        kelas.setdefault(kunci_kelas(r), r.label_kelas)
    for j in entri:
        kelas.setdefault(kunci_kelas(j.ruang_kerja), j.ruang_kerja.label_kelas)
    guru = {r.guru_id: _nama_guru(r.guru) for r in ruang if r.guru_id}
    opsi = []
    if _peran(user) == 'guru':
        opsi.append(('saya', 'Jadwal mengajar saya'))
    opsi.append(('semua', 'Seluruh sekolah'))
    opsi += [('kelas-' + k, 'Kelas ' + v) for k, v in sorted(kelas.items(), key=lambda kv: kv[1].lower())]
    if _peran(user) == 'penuh':
        opsi += [(f'guru-{i}', 'Guru ' + n) for i, n in sorted(guru.items(), key=lambda kv: kv[1].lower())]
    return opsi


@login_required
def jadwal(request):
    user = request.user
    staf = _staf(user)
    entri = _semua_entri(user)
    opsi = _opsi(user, entri) if staf else []
    nilai_opsi = [o[0] for o in opsi]
    tampil = request.GET.get('tampil', '')
    if staf:
        if tampil not in nilai_opsi:
            tampil = 'saya' if _peran(user) == 'guru' else next((v for v in nilai_opsi if v.startswith('kelas-')), 'semua')
        if tampil == 'saya':
            entri = [j for j in entri if j.ruang_kerja.guru_id == user.id]
        elif tampil.startswith('kelas-'):
            entri = [j for j in entri if kunci_kelas(j.ruang_kerja) == tampil[6:]]
        elif tampil.startswith('guru-'):
            entri = [j for j in entri if str(j.ruang_kerja.guru_id) == tampil[5:]]
    label_tampil = dict(opsi).get(tampil, 'Jadwal saya' if not staf else '')

    # rentang waktu
    awal = JAM_AWAL_MIN * 60
    akhir = JAM_AKHIR_MIN * 60
    if entri:
        awal = min(awal, min(_menit(j.jam_mulai) for j in entri) // 60 * 60)
        akhir = max(akhir, -(-max(_menit(j.jam_selesai) for j in entri) // 60) * 60)
    sabtu = any(j.hari == 5 for j in entri)
    hari_tampil = HARI_SEKOLAH if sabtu else HARI_SEKOLAH[:5]
    hari_ini = timezone.localdate().weekday()
    per_kelas = tampil.startswith('kelas-')
    kolom = []
    for h in hari_tampil:
        blok = []
        for j in entri:
            if j.hari != h:
                continue
            r = j.ruang_kerja
            if per_kelas or not staf:
                sub = _nama_guru(r.guru)
            elif tampil == 'semua':
                sub = f"{r.label_kelas} · {_nama_guru(r.guru)}"
            else:
                sub = r.label_kelas
            blok.append({
                'id': j.id, 'mapel': r.mapel, 'jam': _rentang(j), 'sub': sub, 'ruangan': j.ruangan,
                'mulai': _menit(j.jam_mulai), 'selesai': _menit(j.jam_selesai), 'warna': _warna(r.mapel),
                'bisa_ubah': _boleh_ubah(user, r), 'lajur': 0, 'jumlah_lajur': 1,
            })
        _susun_lajur(blok)
        for b in blok:
            b['atas'] = round((b['mulai'] - awal) * MENIT_PX, 1)
            b['tinggi'] = max(round((b['selesai'] - b['mulai']) * MENIT_PX, 1), 22)
            b['kiri'] = round(100 * b['lajur'] / b['jumlah_lajur'], 2)
            b['lebar'] = round(100 / b['jumlah_lajur'], 2)
        kolom.append({'indeks': h, 'nama': NAMA_HARI[h], 'hari_ini': h == hari_ini, 'blok': blok})
    jam_label = [{'atas': (m - awal) * MENIT_PX, 'teks': f"{m // 60:02d}.00"} for m in range(awal, akhir + 1, 60)]
    return render(request, 'ruang_kerja/jadwal.html', {
        'kolom': kolom, 'jam_label': jam_label, 'tinggi': (akhir - awal) * MENIT_PX,
        'opsi': opsi, 'tampil': tampil, 'label_tampil': label_tampil, 'staf': staf,
        'bisa_kelola': staf, 'kosong': not entri,
    })


# ------------------------------------------------------------------ bentrok

def cari_bentrok(ruang, hari, mulai, selesai, ruangan='', abaikan_id=None):
    """Daftar pesan bentrok (kosong bila aman) untuk slot yang akan disimpan."""
    with dalam_sekolah(sekolah_aktif()):
        lain = list(JadwalPelajaran.objects.select_related('ruang_kerja', 'ruang_kerja__guru', 'ruang_kerja__kelas_baru')
                    .filter(hari=hari, jam_mulai__lt=selesai, jam_selesai__gt=mulai).exclude(id=abaikan_id))
    kunci = kunci_kelas(ruang)
    nama_hari = NAMA_HARI[hari]
    pesan = []
    for j in lain:
        r = j.ruang_kerja
        info = f"{r.mapel} ({_rentang(j)})"
        if kunci_kelas(r) == kunci:
            pesan.append(f"{nama_hari}: Kelas {ruang.label_kelas} sudah punya pelajaran {info}.")
        if ruang.guru_id and r.guru_id == ruang.guru_id:
            pesan.append(f"{nama_hari}: {_nama_guru(ruang.guru)} sudah mengajar {info} di Kelas {r.label_kelas}.")
        if ruangan and j.ruangan and j.ruangan.strip().lower() == ruangan.strip().lower():
            pesan.append(f"{nama_hari}: Ruangan {j.ruangan} sudah dipakai {info} oleh Kelas {r.label_kelas}.")
    return pesan


# ------------------------------------------------------------------ form

def _pilihan_ruang(user):
    qs = RuangKerja.objects.select_related('guru', 'kelas_baru').order_by('kelas', 'mapel')
    if _peran(user) == 'guru':
        qs = qs.filter(guru=user)
    return list(qs)


def _form(request, entri=None):
    user = request.user
    if not _staf(user):
        raise PermissionDenied
    pilihan = _pilihan_ruang(user)
    penuh = _peran(user) == 'penuh'
    nilai = {
        'ruang': str(entri.ruang_kerja_id) if entri else request.GET.get('ruang', ''),
        'hari': [str(entri.hari)] if entri else [],
        'jam_mulai': _jam(entri.jam_mulai).replace('.', ':') if entri else '',
        'jam_selesai': _jam(entri.jam_selesai).replace('.', ':') if entri else '',
        'ruangan': entri.ruangan if entri else '',
    }
    if request.method == 'POST':
        nilai = {'ruang': request.POST.get('ruang', '').strip(), 'hari': request.POST.getlist('hari'),
                 'jam_mulai': request.POST.get('jam_mulai', '').strip(),
                 'jam_selesai': request.POST.get('jam_selesai', '').strip(),
                 'ruangan': request.POST.get('ruangan', '').strip()[:60]}
        galat, bentrok = None, []
        ruang = next((r for r in pilihan if str(r.id) == nilai['ruang']), None)
        hari = sorted({int(h) for h in nilai['hari'] if h.isdigit() and int(h) in HARI_SEKOLAH})
        jam_a, jam_b = _jam_form(nilai['jam_mulai']), _jam_form(nilai['jam_selesai'])
        if not ruang:
            galat = 'Pilih mata pelajaran dan kelas.'
        elif not hari or (entri and len(hari) != 1):
            galat = 'Pilih hari.' if not hari else 'Satu entri hanya boleh untuk satu hari.'
        elif not jam_a or not jam_b:
            galat = 'Jam mulai dan jam selesai wajib diisi dengan format yang benar.'
        elif jam_b <= jam_a:
            galat = 'Jam selesai harus setelah jam mulai.'
        else:
            for h in hari:
                bentrok += cari_bentrok(ruang, h, jam_a, jam_b, nilai['ruangan'], entri.id if entri else None)
            if bentrok:
                galat = 'Jadwal bentrok, belum disimpan.'
        if not galat:
            if entri:
                entri.ruang_kerja, entri.hari, entri.jam_mulai, entri.jam_selesai, entri.ruangan = (
                    ruang, hari[0], jam_a, jam_b, nilai['ruangan'])
                entri.save()
            else:
                for h in hari:
                    JadwalPelajaran.objects.create(ruang_kerja=ruang, hari=h, jam_mulai=jam_a, jam_selesai=jam_b,
                                                   ruangan=nilai['ruangan'])
            messages.success(request, 'Jadwal disimpan.')
            return redirect(reverse('ruang_kerja:jadwal') + ('?tampil=saya' if _peran(user) == 'guru' else
                                                               f'?tampil=kelas-{kunci_kelas(ruang)}'))
        messages.error(request, galat)
        for b in bentrok[:6]:
            messages.warning(request, b)
    return render(request, 'ruang_kerja/jadwal_form.html', {
        'entri': entri, 'nilai': nilai, 'hari_choices': [(h, NAMA_HARI[h]) for h in HARI_SEKOLAH],
        'ruang_list': [{'id': str(r.id), 'label': f"{r.mapel} - {r.label_kelas}" + (f" ({_nama_guru(r.guru)})" if penuh else '')}
                       for r in pilihan],
    })


@login_required
def jadwal_tambah(request):
    return _form(request)


@login_required
def jadwal_edit(request, jadwal_id):
    entri = get_object_or_404(JadwalPelajaran.objects.select_related('ruang_kerja'), id=jadwal_id)
    if not _boleh_ubah(request.user, entri.ruang_kerja):
        raise PermissionDenied
    return _form(request, entri)


@login_required
@require_POST
def jadwal_hapus(request, jadwal_id):
    entri = get_object_or_404(JadwalPelajaran.objects.select_related('ruang_kerja'), id=jadwal_id)
    if not _boleh_ubah(request.user, entri.ruang_kerja):
        raise PermissionDenied
    entri.delete()
    messages.success(request, 'Jadwal dihapus.')
    return redirect('ruang_kerja:jadwal')


# ------------------------------------------------------------------ kalender

def entri_kalender(user, awal, akhir, libur):
    """Pasangan (tanggal, JadwalPelajaran) untuk kalender. Kepsek/admin tidak mendapat pelajaran
    (jadwal seluruh sekolah terlalu ramai; mereka memakai halaman Jadwal)."""
    peran = _peran(user)
    if peran == 'penuh':
        return []
    if peran == 'guru':
        daftar = [j for j in _semua_entri(user) if j.ruang_kerja.guru_id == user.id]
    else:
        daftar = _semua_entri(user)
    if not daftar:
        return []
    per_hari = {}
    for j in daftar:
        per_hari.setdefault(j.hari, []).append(j)
    hasil, tgl = [], awal
    while tgl <= akhir:
        if tgl.weekday() in per_hari and tgl not in libur:
            hasil += [(tgl, j) for j in per_hari[tgl.weekday()]]
        tgl += datetime.timedelta(days=1)
    return hasil
