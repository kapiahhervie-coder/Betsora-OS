"""Arsip portofolio akhir tahun: satu berkas ZIP berisi halaman portofolio yang bisa dibuka tanpa internet
(index.html, tampilan sama dengan tema jenjangnya) beserta semua foto, video, audio, dan dokumen karya.

Isi dan izinnya sama persis dengan halaman portofolio (dibangun dari fungsi yang sama): pemilik, orang tuanya
dan staf mengunduh arsip satu siswa; hanya staf yang mengunduh arsip satu kelas. Karya privat hanya ikut bila
pengguna memang boleh melihatnya. Video yang berupa tautan YouTube/Google Drive tidak bisa disalin, jadi
ditulis sebagai tautan (perlu internet); video yang diunggah sebagai berkas ikut masuk dan bisa diputar offline.
"""
import os
import re
import shutil
import tempfile
import time
import zipfile

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.http import require_safe

from accounts.models import Siswa
from accounts.permissions import hanya_staf

from .views import AKSES_PENUH, susun_konteks_portofolio, tingkat_akses

EKSTENSI_GAMBAR = {'.jpg', '.jpeg', '.png', '.gif', '.webp'}
EKSTENSI_VIDEO = {'.mp4', '.webm'}
EKSTENSI_AUDIO = {'.mp3'}
# Sudah terkompresi: disimpan apa adanya supaya cepat dan tidak membengkak.
EKSTENSI_TANPA_KOMPRESI = EKSTENSI_GAMBAR | EKSTENSI_VIDEO | EKSTENSI_AUDIO | {'.pdf', '.docx', '.pptx', '.xlsx'}

BACA_SAYA = """ARSIP PORTOFOLIO - {nama}
Tahun ajaran {tahun}, dibuat {tanggal}

Cara membuka:
1. Ekstrak (Extract All) berkas ZIP ini ke sebuah folder. Jangan dibuka langsung dari dalam ZIP.
2. Klik dua kali berkas "index.html". Halaman terbuka di browser, tanpa internet.
3. Foto, video, audio, dan dokumen karya ada di folder "media". Folder ini harus tetap berdampingan
   dengan index.html agar gambar dan video tetap tampil.

Catatan:
- Video yang berasal dari tautan YouTube/Google Drive tidak bisa disimpan di arsip; yang tersimpan adalah
  tautannya (butuh internet untuk menontonnya).
- Untuk mendapatkan PDF: buka index.html, klik tombol "Cetak / Simpan PDF", lalu pilih "Simpan sebagai PDF".
"""


def tahun_ajaran(tgl):
    return f'{tgl.year}/{tgl.year + 1}' if tgl.month >= 7 else f'{tgl.year - 1}/{tgl.year}'


def _tautan_tonton(karya):
    """(alamat, nama layanan) untuk video tautan, atau ('', '') bila bukan YouTube/Drive yang sah."""
    emb = karya.get_video_embed()   # sudah divalidasi; hanya YouTube/Drive dengan ID sah yang lolos
    if emb.startswith('https://www.youtube.com/embed/'):
        return 'https://www.youtube.com/watch?v=' + emb.rsplit('/', 1)[1], 'YouTube'
    if emb.startswith('https://drive.google.com/file/d/') and emb.endswith('/preview'):
        return emb[:-len('/preview')] + '/view', 'Google Drive'
    return '', ''


def _jenis_media(ext):
    if ext in EKSTENSI_GAMBAR:
        return 'gambar'
    if ext in EKSTENSI_VIDEO:
        return 'video'
    if ext in EKSTENSI_AUDIO:
        return 'audio'
    if ext == '.pdf':
        return 'pdf'
    return 'lain'


def _salin_berkas(zf, sumber, nama_zip, ext):
    info = zipfile.ZipInfo(nama_zip, date_time=time.localtime()[:6])
    info.compress_type = zipfile.ZIP_STORED if ext in EKSTENSI_TANPA_KOMPRESI else zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    with zf.open(info, 'w') as tujuan:
        shutil.copyfileobj(sumber, tujuan, 1024 * 256)


def tulis_arsip(zf, awalan, request, siswa, akses):
    """Menulis index.html dan folder media seorang siswa ke `zf` di bawah `awalan` ('' atau 'Nama/')."""
    konteks = susun_konteks_portofolio(request, siswa, akses, '')
    hari_ini = timezone.localdate()
    for urut, karya in enumerate(konteks['karya_list'], 1):
        info = {'jenis': '', 'path': '', 'nama': '', 'hilang': False}
        if karya.file:
            ext = os.path.splitext(karya.file.name)[1].lower()
            if not re.fullmatch(r'\.[a-z0-9]{1,6}', ext):
                ext = ''
            info['nama'] = os.path.basename(karya.file.name)
            info['jenis'] = _jenis_media(ext)
            relatif = f"media/{urut:03d}-{slugify(karya.judul)[:40] or 'karya'}{ext}"
            try:
                with karya.file.open('rb') as sumber:
                    _salin_berkas(zf, sumber, awalan + relatif, ext)
                info['path'] = relatif
            except (FileNotFoundError, ValueError, OSError):
                info['hilang'] = True
        karya.arsip = info
        karya.tautan_tonton, karya.layanan_tonton = _tautan_tonton(karya)
    konteks.update({'tahun_ajaran': tahun_ajaran(hari_ini), 'dibuat': hari_ini})
    zf.writestr(awalan + 'index.html', render_to_string('portofolio/arsip.html', konteks))
    return konteks


def _kirim_zip(isi_fn, nama_berkas):
    tmp = tempfile.SpooledTemporaryFile(max_size=64 * 1024 * 1024)
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED) as zf:
        isi_fn(zf)
    tmp.seek(0)
    respons = FileResponse(tmp, as_attachment=True, filename=nama_berkas, content_type='application/zip')
    respons['Cache-Control'] = 'private, no-store'
    respons['X-Content-Type-Options'] = 'nosniff'
    return respons


@login_required
@require_safe
def arsip_siswa(request, siswa_id):
    siswa = get_object_or_404(Siswa, id=siswa_id)
    akses = tingkat_akses(request.user, siswa)
    if akses != AKSES_PENUH:
        raise PermissionDenied
    hari_ini = timezone.localdate()

    def isi(zf):
        tulis_arsip(zf, '', request, siswa, akses)
        zf.writestr('BACA-SAYA.txt', BACA_SAYA.format(nama=siswa.nama, tahun=tahun_ajaran(hari_ini),
                                                      tanggal=hari_ini.strftime('%d-%m-%Y')))
    nama = f"Portofolio-{slugify(siswa.nama) or siswa.id}-{tahun_ajaran(hari_ini).replace('/', '-')}.zip"
    return _kirim_zip(isi, nama)


@login_required
@hanya_staf
@require_safe
def arsip_kelas(request):
    kelas = request.GET.get('kelas', '').strip()
    daftar = Siswa.objects.filter(aktif=True)
    if kelas:
        daftar = daftar.filter(kelas=kelas)
    daftar = list(daftar.order_by('kelas', 'nama'))
    if not daftar:
        raise Http404
    hari_ini = timezone.localdate()

    def isi(zf):
        for siswa in daftar:
            akses = tingkat_akses(request.user, siswa)
            if akses != AKSES_PENUH:
                continue
            tulis_arsip(zf, f"{slugify(siswa.nama) or 'siswa'}-{siswa.id}/", request, siswa, akses)
        zf.writestr('BACA-SAYA.txt', BACA_SAYA.format(nama=f'Kelas {kelas}' if kelas else 'Semua kelas',
                                                      tahun=tahun_ajaran(hari_ini),
                                                      tanggal=hari_ini.strftime('%d-%m-%Y'))
                    + '\nSetiap siswa punya foldernya sendiri; buka index.html di dalam folder siswa yang dituju.\n')
    nama = f"Arsip-Portofolio-{slugify(kelas) or 'semua-kelas'}-{tahun_ajaran(hari_ini).replace('/', '-')}.zip"
    return _kirim_zip(isi, nama)
