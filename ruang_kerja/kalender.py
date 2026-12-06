"""Kalender terpadu: tenggat tugas, tenggat misi, acara/libur sekolah, tanggal rapor, dan pengingat absensi.

Satu fungsi (`kumpulkan`) menyatukan semua sumber menjadi daftar kejadian per tanggal. Hak lihat mengikuti peran:
guru melihat ruang kerjanya, kepsek/admin melihat satu sekolah, siswa melihat ruang kerja yang ia ikuti,
orang tua melihat milik anaknya. Pembatasan sekolah dijaga oleh SekolahManager di tiap model.
"""
import calendar
import datetime

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from .models import Acara, AnggotaRuangKerja, RaporSemester, RuangKerja, SubmisiTugas, Tugas

NAMA_BULAN = ['', 'Januari', 'Februari', 'Maret', 'April', 'Mei', 'Juni', 'Juli', 'Agustus',
              'September', 'Oktober', 'November', 'Desember']
NAMA_HARI = ['Senin', 'Selasa', 'Rabu', 'Kamis', 'Jumat', 'Sabtu', 'Minggu']
JENIS_LABEL = {
    'tugas': 'Tenggat tugas', 'misi': 'Tenggat misi', 'acara': 'Acara', 'ujian': 'Ujian',
    'rapat': 'Rapat', 'libur': 'Libur', 'rapor': 'Rapor', 'absensi': 'Absensi', 'pelajaran': 'Pelajaran',
}
BATAS_ABSENSI_HARI = 14


def _peran(user):
    if user.is_superuser or user.role in ('kepsek', 'admin'):
        return 'penuh'
    if user.role == 'guru':
        return 'guru'
    if user.role == 'siswa':
        return 'siswa'
    return 'ortu'


def _staf(user):
    return _peran(user) in ('penuh', 'guru')


def _siswa_terkait(user):
    if user.role == 'siswa':
        return getattr(user, 'profil_siswa', None)
    if user.role == 'orangtua':
        return user.anak
    return None


def _jam(t):
    return t.strftime('%H.%M') if t else ''


def _tanggal_lokal(dt):
    return timezone.localtime(dt) if timezone.is_aware(dt) else dt


def _acara_terlihat(user, awal, akhir):
    qs = Acara.objects.select_related('ruang_kerja').filter(tanggal_mulai__lte=akhir).filter(
        Q(tanggal_selesai__gte=awal) | Q(tanggal_selesai__isnull=True, tanggal_mulai__gte=awal))
    peran = _peran(user)
    if peran == 'penuh':
        return qs
    if peran == 'guru':
        return qs.filter(Q(ruang_kerja__isnull=True) | Q(ruang_kerja__guru=user))
    siswa = _siswa_terkait(user)
    if not siswa:
        return qs.filter(ruang_kerja__isnull=True)
    ruang_ids = AnggotaRuangKerja.objects.filter(siswa=siswa).values_list('ruang_kerja_id', flat=True)
    return qs.filter(Q(ruang_kerja__isnull=True) | Q(ruang_kerja_id__in=list(ruang_ids)))


def kumpulkan(user, awal, akhir):
    """Daftar kejadian (dict) antara awal..akhir (date, inklusif), urut tanggal lalu jam."""
    hasil = []
    siswa = _siswa_terkait(user)
    staf = _staf(user)
    hari_ini = timezone.localdate()

    def tambah(jenis, tgl, judul, **lain):
        hasil.append({'jenis': jenis, 'tanggal': tgl.isoformat(), 'judul': judul, 'jam': lain.pop('jam', ''),
                      'detail': lain.pop('detail', ''), 'url': lain.pop('url', ''),
                      'status': lain.pop('status', ''), 'telat': lain.pop('telat', False), **lain})

    # --- tenggat tugas
    tugas_qs = Tugas.objects.select_related('ruang_kerja').filter(deadline__isnull=False)
    if not staf:
        if not siswa:
            tugas_qs = tugas_qs.none()
        else:
            ruang_ids = list(AnggotaRuangKerja.objects.filter(siswa=siswa).values_list('ruang_kerja_id', flat=True))
            tugas_qs = tugas_qs.filter(ruang_kerja_id__in=ruang_ids)
    tugas_list = [t for t in tugas_qs if awal <= _tanggal_lokal(t.deadline).date() <= akhir]
    sudah = set()
    if siswa and tugas_list:
        sudah = set(SubmisiTugas.objects.filter(siswa=siswa, tugas__in=tugas_list).values_list('tugas_id', flat=True))
    for t in tugas_list:
        waktu = _tanggal_lokal(t.deadline)
        status, telat = '', False
        if siswa:
            if t.id in sudah:
                status = 'Sudah dikumpulkan'
            else:
                status = 'Belum dikumpulkan'
                telat = waktu.date() < hari_ini
        tambah('tugas', waktu.date(), t.judul, jam=_jam(waktu.time()), url=reverse('ruang_kerja:detail_tugas', args=[t.id]),
               detail=f"{t.ruang_kerja.mapel} - {t.ruang_kerja.label_kelas}", status=status, telat=telat)

    # --- tenggat misi
    from misi.models import PengerjaanMisi, PenugasanMisi
    misi_qs = PenugasanMisi.objects.select_related('misi', 'ruang_kerja').filter(tenggat__isnull=False)
    if not staf:
        if not siswa:
            misi_qs = misi_qs.none()
        else:
            ruang_ids = list(AnggotaRuangKerja.objects.filter(siswa=siswa).values_list('ruang_kerja_id', flat=True))
            misi_qs = misi_qs.filter(ruang_kerja_id__in=ruang_ids)
    misi_list = [p for p in misi_qs if awal <= _tanggal_lokal(p.tenggat).date() <= akhir]
    selesai = {}
    if siswa and misi_list:
        selesai = dict(PengerjaanMisi.objects.filter(siswa=siswa, misi__in=[p.misi for p in misi_list]).values_list('misi_id', 'status'))
    for p in misi_list:
        waktu = _tanggal_lokal(p.tenggat)
        status, telat = '', False
        if siswa:
            st = selesai.get(p.misi_id)
            status = {'selesai': 'Selesai', 'menunggu': 'Menunggu konfirmasi', 'berjalan': 'Sedang dikerjakan'}.get(st, 'Belum dimulai')
            telat = st != 'selesai' and waktu.date() < hari_ini
        if user.role == 'siswa':
            url = reverse('misi:detail', args=[p.misi.slug])
        elif user.role == 'orangtua':
            url = reverse('misi:panel_orangtua')
        else:
            url = reverse('misi:panel_guru')
        tambah('misi', waktu.date(), p.misi.judul, jam=_jam(waktu.time()), url=url,
               detail=f"{p.ruang_kerja.mapel} - {p.ruang_kerja.label_kelas}", status=status, telat=telat)

    # --- acara, ujian, rapat, libur (satu entri per hari yang dilewati)
    libur = set()
    for a in _acara_terlihat(user, awal, akhir):
        selesai_tgl = a.tanggal_selesai or a.tanggal_mulai
        hari = max(a.tanggal_mulai, awal)
        while hari <= min(selesai_tgl, akhir):
            jam = _jam(a.jam_mulai) + (f" - {_jam(a.jam_selesai)}" if a.jam_mulai and a.jam_selesai else '')
            untuk = 'Seluruh sekolah' if not a.ruang_kerja_id else f"{a.ruang_kerja.mapel} - {a.ruang_kerja.label_kelas}"
            tambah(a.jenis, hari, a.judul, jam=jam, detail=(a.deskripsi + '\n' if a.deskripsi else '') + untuk,
                   acara_id=a.id)
            if a.jenis == 'libur' and not a.ruang_kerja_id:
                libur.add(hari)
            hari += datetime.timedelta(days=1)

    # --- jadwal pelajaran (hari libur seluruh sekolah dilewati)
    from .jadwal import entri_kalender
    for tgl, j in entri_kalender(user, awal, akhir, libur):
        r = j.ruang_kerja
        siapa = f"{r.label_kelas}" if staf else (r.guru.get_full_name() or r.guru.username if r.guru else '')
        tambah('pelajaran', tgl, r.mapel, jam=f"{_jam(j.jam_mulai)} - {_jam(j.jam_selesai)}",
               detail=' · '.join(x for x in (siapa, j.ruangan) if x), url=reverse('ruang_kerja:jadwal'))

    # --- tanggal pembagian rapor
    rapor = RaporSemester.objects.filter(tanggal_rapor__gte=awal, tanggal_rapor__lte=akhir)
    if siswa:
        rapor = rapor.filter(siswa=siswa)
    for tgl in sorted(set(rapor.values_list('tanggal_rapor', flat=True))):
        tambah('rapor', tgl, 'Pembagian rapor', url=reverse('ruang_kerja:rapor_daftar') if staf else '')

    # --- pengingat absensi (hanya staf, mode formal, hari kerja yang lewat dan belum diisi sama sekali)
    if staf:
        from pengaturan.models import PengaturanSekolah
        from accounts.models import Siswa
        from kelas.models import Absensi
        if PengaturanSekolah.get_settings().mode == 'formal' and Siswa.objects.filter(aktif=True).exists():
            batas_awal = max(awal, hari_ini - datetime.timedelta(days=BATAS_ABSENSI_HARI))
            batas_akhir = min(akhir, hari_ini)
            if batas_awal <= batas_akhir:
                terisi = set(Absensi.objects.filter(tanggal__gte=batas_awal, tanggal__lte=batas_akhir).values_list('tanggal', flat=True))
                hari = batas_awal
                while hari <= batas_akhir:
                    if hari.weekday() < 5 and hari not in terisi and hari not in libur:
                        tambah('absensi', hari, 'Absensi belum diisi',
                               url=reverse('kelas:absensi') + f'?tanggal={hari.isoformat()}')
                    hari += datetime.timedelta(days=1)

    hasil.sort(key=lambda e: (e['tanggal'], e['jam'] or '99', e['judul']))
    return hasil


def _bulan_dari_request(request):
    mentah = request.GET.get('bulan', '')
    try:
        tahun, bulan = (int(x) for x in mentah.split('-'))
        return datetime.date(tahun, bulan, 1)
    except (ValueError, TypeError):
        return timezone.localdate().replace(day=1)


@login_required
def kalender(request):
    pertama = _bulan_dari_request(request)
    hari_ini = timezone.localdate()
    minggu_data = calendar.Calendar(firstweekday=0).monthdatescalendar(pertama.year, pertama.month)
    awal, akhir = minggu_data[0][0], minggu_data[-1][-1]
    kejadian = kumpulkan(request.user, awal, akhir)
    per_hari = {}
    for e in kejadian:
        per_hari.setdefault(e['tanggal'], []).append(e)
    minggu = []
    for pekan in minggu_data:
        baris = []
        for d in pekan:
            iso = d.isoformat()
            daftar = per_hari.get(iso, [])
            baris.append({'tanggal': d, 'iso': iso, 'bulan_ini': d.month == pertama.month, 'hari_ini': d == hari_ini,
                          'akhir_pekan': d.weekday() >= 5, 'jumlah': sum(1 for e in daftar if e['jenis'] != 'pelajaran'),
                          'titik': sorted({e['jenis'] for e in daftar if e['jenis'] != 'pelajaran'})[:4]})
        minggu.append(baris)
    sebelum = (pertama - datetime.timedelta(days=1)).replace(day=1)
    sesudah = (pertama + datetime.timedelta(days=32)).replace(day=1)
    awal_terpilih = hari_ini.isoformat() if (hari_ini.year, hari_ini.month) == (pertama.year, pertama.month) else pertama.isoformat()
    dipakai = sorted({e['jenis'] for e in kejadian}, key=list(JENIS_LABEL).index)
    return render(request, 'ruang_kerja/kalender.html', {
        'minggu': minggu, 'nama_hari': [h[:3] for h in NAMA_HARI],
        'bulan_label': f"{NAMA_BULAN[pertama.month]} {pertama.year}",
        'bulan_sebelum': sebelum.strftime('%Y-%m'), 'bulan_sesudah': sesudah.strftime('%Y-%m'),
        'bulan_ini_param': hari_ini.strftime('%Y-%m'),
        'data': {'kejadian': per_hari, 'terpilih': awal_terpilih, 'hari': NAMA_HARI, 'bulan': NAMA_BULAN,
                 'label': JENIS_LABEL, 'dipakai': dipakai},
        'bisa_kelola': _staf(request.user),
        'jumlah_bulan_ini': sum(1 for e in kejadian if e['jenis'] != 'pelajaran' and e['tanggal'][:7] == pertama.strftime('%Y-%m')),
    })


# ------------------------------------------------------------------ kelola acara

def _boleh_ubah(user, acara):
    peran = _peran(user)
    return peran == 'penuh' or (peran == 'guru' and acara.dibuat_oleh_id == user.id)


def _tgl(teks):
    try:
        return datetime.date.fromisoformat((teks or '').strip())
    except ValueError:
        return None


def _jam_form(teks):
    teks = (teks or '').strip()
    if not teks:
        return None
    try:
        return datetime.time.fromisoformat(teks)
    except ValueError:
        return False


def _ruang_pilihan(user):
    return RuangKerja.objects.all().order_by('kelas', 'mapel')


def _form_acara(request, acara=None):
    user = request.user
    if not _staf(user):
        raise PermissionDenied
    boleh_sekolah = _peran(user) == 'penuh'
    ruang_list = list(_ruang_pilihan(user))
    nilai = {
        'judul': acara.judul if acara else '', 'jenis': acara.jenis if acara else 'acara',
        'tanggal_mulai': acara.tanggal_mulai.isoformat() if acara else request.GET.get('tanggal', ''),
        'tanggal_selesai': acara.tanggal_selesai.isoformat() if acara and acara.tanggal_selesai else '',
        'jam_mulai': _jam(acara.jam_mulai).replace('.', ':') if acara else '',
        'jam_selesai': _jam(acara.jam_selesai).replace('.', ':') if acara else '',
        'deskripsi': acara.deskripsi if acara else '',
        'untuk': ('ruang:%s' % acara.ruang_kerja_id if acara and acara.ruang_kerja_id else ('sekolah' if boleh_sekolah else '')),
    }
    if request.method == 'POST':
        nilai = {k: request.POST.get(k, '').strip() for k in nilai}
        galat = None
        mulai, selesai = _tgl(nilai['tanggal_mulai']), _tgl(nilai['tanggal_selesai'])
        jam_a, jam_b = _jam_form(nilai['jam_mulai']), _jam_form(nilai['jam_selesai'])
        ruang = None
        if not nilai['judul']:
            galat = 'Judul wajib diisi.'
        elif nilai['jenis'] not in dict(Acara.JENIS_CHOICES):
            galat = 'Jenis acara tidak dikenal.'
        elif not mulai:
            galat = 'Tanggal mulai wajib diisi.'
        elif nilai['tanggal_selesai'] and (not selesai or selesai < mulai):
            galat = 'Tanggal selesai tidak boleh sebelum tanggal mulai.'
        elif jam_a is False or jam_b is False:
            galat = 'Format jam tidak valid.'
        elif jam_a and jam_b and jam_b < jam_a:
            galat = 'Jam selesai tidak boleh sebelum jam mulai.'
        elif nilai['untuk'] == 'sekolah':
            if not boleh_sekolah:
                galat = 'Hanya kepala sekolah atau admin yang dapat membuat agenda untuk seluruh sekolah.'
        elif nilai['untuk'].startswith('ruang:') and nilai['untuk'][6:].isdigit():
            ruang = next((r for r in ruang_list if r.id == int(nilai['untuk'][6:])), None)
            if not ruang:
                galat = 'Ruang kerja tidak ditemukan.'
        else:
            galat = 'Pilih untuk siapa agenda ini.'
        if not galat:
            if acara is None:
                acara = Acara(dibuat_oleh=user)
            acara.judul, acara.jenis = nilai['judul'][:150], nilai['jenis']
            acara.tanggal_mulai, acara.tanggal_selesai = mulai, (selesai if selesai and selesai != mulai else None)
            acara.jam_mulai, acara.jam_selesai = jam_a, jam_b
            acara.deskripsi, acara.ruang_kerja = nilai['deskripsi'], ruang
            acara.save()
            messages.success(request, f'Agenda "{acara.judul}" disimpan.')
            return redirect(reverse('ruang_kerja:kalender') + '?bulan=' + mulai.strftime('%Y-%m'))
        messages.error(request, galat)
    return render(request, 'ruang_kerja/kalender_acara_form.html', {
        'acara': acara, 'nilai': nilai, 'boleh_sekolah': boleh_sekolah,
        'ruang_list': [{'nilai': f'ruang:{r.id}', 'label': f'{r.mapel} - {r.label_kelas}'} for r in ruang_list],
        'jenis_choices': Acara.JENIS_CHOICES,
    })


@login_required
def acara_tambah(request):
    return _form_acara(request)


@login_required
def acara_edit(request, acara_id):
    acara = get_object_or_404(Acara, id=acara_id)
    if not _boleh_ubah(request.user, acara):
        raise PermissionDenied
    return _form_acara(request, acara)


@login_required
def acara_hapus(request, acara_id):
    acara = get_object_or_404(Acara, id=acara_id)
    if not _boleh_ubah(request.user, acara):
        raise PermissionDenied
    bulan = acara.tanggal_mulai.strftime('%Y-%m')
    if request.method == 'POST':
        acara.delete()
        messages.success(request, 'Agenda dihapus.')
    return redirect(reverse('ruang_kerja:kalender') + '?bulan=' + bulan)
