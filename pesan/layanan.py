"""Aturan dan alat bantu chat: siapa boleh menghubungi siapa, grup otomatis per ruang kerja,
ringkasan daftar percakapan, penghitung pesan belum dibaca, dan serialisasi pesan untuk tampilan."""
import datetime
import os

from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from accounts.models import Siswa, User
from accounts.tenancy import _norm_kelas

from .models import AnggotaGrup, Grup, Percakapan, PesanGrup, PesanPribadi

MAKS_ISI = 2000
MAKS_BERKAS = 5 * 1024 * 1024
EKSTENSI_GAMBAR = {'.jpg', '.jpeg', '.png', '.gif', '.webp'}
EKSTENSI_BOLEH = EKSTENSI_GAMBAR | {'.pdf', '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx', '.txt', '.csv'}
JUMLAH_WARNA = 8


def nama_tampil(user):
    return (user.get_full_name() or user.username) if user else 'Pengguna'


def inisial(teks):
    kata = [k for k in (teks or '').replace('-', ' ').split() if k]
    if not kata:
        return '?'
    return (kata[0][0] + (kata[1][0] if len(kata) > 1 else (kata[0][1:2] or ''))).upper()


def teman_sekelas_ids(user):
    """id akun siswa yang sekelas dengan `user` (siswa)."""
    profil = getattr(user, 'profil_siswa', None)
    if not profil:
        return set()
    kunci = _norm_kelas(profil.kelas)
    return {s.user_id for s in Siswa.objects.filter(user__isnull=False).exclude(user_id=user.id)
            if _norm_kelas(s.kelas) == kunci}


def kontak_boleh(user):
    """Akun yang boleh dihubungi `user`. Siswa: guru dan teman sekelas. Peran lain: semua akun di sekolahnya."""
    if user.role == 'siswa':
        return User.objects.filter(Q(role='guru') | Q(id__in=teman_sekelas_ids(user))).exclude(id=user.id)
    return User.objects.exclude(id=user.id)


def sinkron_grup_ruang(user):
    """Pastikan tiap ruang kerja guru/siswa ini punya grup otomatis dengan anggota yang mutakhir."""
    from ruang_kerja.models import AnggotaRuangKerja, RuangKerja
    if user.role == 'guru':
        ruang = RuangKerja.objects.filter(guru=user)
    elif user.role == 'siswa' and getattr(user, 'profil_siswa', None):
        ids = AnggotaRuangKerja.objects.filter(siswa=user.profil_siswa).values_list('ruang_kerja_id', flat=True)
        ruang = RuangKerja.objects.filter(id__in=list(ids))
    else:
        return
    for r in ruang.select_related('guru'):
        nama = f"{r.mapel} - {r.label_kelas}"[:80]
        grup, baru = Grup.objects.get_or_create(ruang_kerja=r, defaults={'nama': nama, 'sekolah_id': user.sekolah_id,
                                                                         'dibuat_oleh': r.guru})
        if not baru and grup.nama != nama:
            grup.nama = nama
            grup.save(update_fields=['nama', 'diperbarui_pada'])
        ingin = {}
        if r.guru_id:
            ingin[r.guru_id] = True
        for a in AnggotaRuangKerja.objects.filter(ruang_kerja=r).select_related('siswa'):
            if a.siswa.user_id:
                ingin.setdefault(a.siswa.user_id, False)
        ada = {a.user_id: a for a in grup.anggota.all()}
        for uid, admin in ingin.items():
            if uid not in ada:
                AnggotaGrup.objects.create(grup=grup, user_id=uid, admin=admin)
            elif ada[uid].admin != admin:
                ada[uid].admin = admin
                ada[uid].save(update_fields=['admin'])
        for uid, a in ada.items():
            if uid not in ingin:
                a.delete()


def _waktu(dt):
    return timezone.localtime(dt) if timezone.is_aware(dt) else dt


def label_waktu(w):
    """'18.07' untuk hari ini, 'Kemarin', atau 'd/m/yy' (zona waktu sekolah, bukan peramban)."""
    hari = timezone.localdate()
    if w.date() == hari:
        return w.strftime('%H.%M')
    if (hari - w.date()).days == 1:
        return 'Kemarin'
    return f"{w.day}/{w.month}/{w.strftime('%y')}"


def status_pesan(m, jenis, anggota=None, aktif_lawan=None):
    """'kirim' (terkirim), 'terima' (diterima penerima) atau 'baca' (sudah dibaca).
    Di grup: 'terima'/'baca' bila semua anggota lain sudah menerima/membaca."""
    if jenis == 'pribadi':
        if m.sudah_dibaca:
            return 'baca'
        return 'terima' if aktif_lawan and aktif_lawan >= m.dikirim_pada else 'kirim'
    lain = [a for a in (anggota or []) if a.user_id != m.pengirim_id]
    if not lain:
        return 'kirim'
    if all(a.terakhir_dibaca >= m.dikirim_pada for a in lain):
        return 'baca'
    if all(a.user.terakhir_aktif and a.user.terakhir_aktif >= m.dikirim_pada for a in lain):
        return 'terima'
    return 'kirim'


def peta_status(user, jenis, terlihat, anggota=None, aktif_lawan=None):
    """{id pesan: status} untuk pesan terbaru milik `user`, agar tanda centang yang sudah tampil bisa diperbarui."""
    return {m.id: status_pesan(m, jenis, anggota, aktif_lawan)
            for m in terlihat.filter(pengirim=user, dihapus=False).order_by('-id')[:60]}


def tandai_aktif(user):
    """Catat aktivitas terakhir `user` (dipakai sebagai tanda 'pesan sudah diterima' di sisi pengirim).
    Hanya menulis ke database bila catatan sebelumnya lebih tua dari beberapa detik."""
    sekarang = timezone.now()
    terakhir = user.terakhir_aktif
    if terakhir is None or (sekarang - terakhir).total_seconds() > 3:
        User.objects.filter(pk=user.pk).update(terakhir_aktif=sekarang)
        user.terakhir_aktif = sekarang


def tandai_dibaca_pribadi(percakapan, user):
    percakapan.pesan.filter(sudah_dibaca=False).exclude(pengirim=user).update(sudah_dibaca=True)


def pesan_json(m, user, jenis, admin=False, anggota=None, aktif_lawan=None):
    """Satu pesan dalam bentuk yang dipakai tampilan. jenis: 'pribadi' atau 'grup'.
    `admin`: user adalah admin grup ini (boleh menghapus pesan siapa pun di grup)."""
    w = _waktu(m.dikirim_pada)
    lamp = None
    if m.dihapus:
        return {'id': m.id, 'saya': m.pengirim_id == user.id, 'pengirim': nama_tampil(m.pengirim),
                'warna': m.pengirim_id % JUMLAH_WARNA, 'isi': '', 'jam': w.strftime('%H.%M'),
                'tanggal': w.date().isoformat(), 'lampiran': None, 'dihapus': True, 'bisa_hapus': False}
    if m.lampiran:
        nama = m.nama_lampiran or os.path.basename(m.lampiran.name)
        lamp = {'nama': nama, 'url': reverse('pesan:lampiran', args=[jenis, m.id]),
                'gambar': os.path.splitext(nama)[1].lower() in EKSTENSI_GAMBAR}
    return {'id': m.id, 'saya': m.pengirim_id == user.id, 'pengirim': nama_tampil(m.pengirim),
            'warna': m.pengirim_id % JUMLAH_WARNA, 'isi': m.isi, 'jam': w.strftime('%H.%M'),
            'tanggal': w.date().isoformat(), 'lampiran': lamp, 'dihapus': False,
            'bisa_hapus': m.pengirim_id == user.id or admin,
            'status': status_pesan(m, jenis, anggota, aktif_lawan) if m.pengirim_id == user.id else ''}


def _cuplikan(m, user, grup=False):
    if m is None:
        return ''
    isi = m.isi.strip() if m.isi else ''
    if m.dihapus:
        isi = 'Pesan ini dihapus'
    elif m.lampiran and not isi:
        isi = '\U0001F4CE ' + (m.nama_lampiran or 'Lampiran')
    awalan = ''
    if grup:
        awalan = 'Kamu: ' if m.pengirim_id == user.id else nama_tampil(m.pengirim).split(' ')[0] + ': '
    return (awalan + isi)[:80]


def belum_pribadi(user):
    total = 0
    for p in Percakapan.objects.filter(Q(peserta_1=user) | Q(peserta_2=user)):
        total += p.pesan_terlihat(user).filter(sudah_dibaca=False, dihapus=False).exclude(pengirim=user).count()
    return total


def pesan_grup_terlihat(anggota):
    qs = PesanGrup.objects.filter(grup_id=anggota.grup_id)
    return qs.filter(dikirim_pada__gt=anggota.bersih_pada) if anggota.bersih_pada else qs


def belum_grup_per(user):
    """{grup_id: jumlah belum dibaca}."""
    hasil = {}
    for a in AnggotaGrup.objects.filter(user=user):
        n = pesan_grup_terlihat(a).filter(dikirim_pada__gt=a.terakhir_dibaca, dihapus=False).exclude(pengirim=user).count()
        if n:
            hasil[a.grup_id] = n
    return hasil


def total_belum(user):
    return belum_pribadi(user) + sum(belum_grup_per(user).values())


def susun_daftar(user, aktif=None):
    """Daftar gabungan percakapan pribadi dan grup, terbaru di atas."""
    item = []
    pribadi = Percakapan.objects.filter(Q(peserta_1=user) | Q(peserta_2=user)).select_related('peserta_1', 'peserta_2').distinct()
    for p in pribadi:
        lawan = p.lawan_bicara(user)
        terlihat = p.pesan_terlihat(user)
        terakhir = terlihat.select_related('pengirim').last()
        if terakhir is None and p.batas_bersih(user):
            continue   # riwayat sudah dihapus dan belum ada pesan baru
        belum = terlihat.filter(sudah_dibaca=False, dihapus=False).exclude(pengirim=user).count()
        waktu = _waktu(terakhir.dikirim_pada if terakhir else p.dibuat_pada)
        kunci = f'p{lawan.id}'
        item.append({'kunci': kunci, 'jenis': 'pribadi', 'nama': nama_tampil(lawan), 'inisial': inisial(nama_tampil(lawan)),
                     'warna': lawan.id % JUMLAH_WARNA, 'url': reverse('pesan:chat', args=[lawan.id]),
                     'cuplikan': _cuplikan(terakhir, user), 'belum': belum, 'urut': waktu.isoformat(),
                     'waktu': label_waktu(waktu), 'ada_pesan': terakhir is not None, 'aktif': kunci == aktif})
    belum_g = belum_grup_per(user)
    for a in AnggotaGrup.objects.filter(user=user).select_related('grup'):
        g = a.grup
        terakhir = pesan_grup_terlihat(a).select_related('pengirim').last()
        waktu = _waktu(terakhir.dikirim_pada if terakhir else g.dibuat_pada)
        kunci = f'g{g.id}'
        item.append({'kunci': kunci, 'jenis': 'grup', 'nama': g.nama, 'inisial': inisial(g.nama),
                     'warna': g.id % JUMLAH_WARNA, 'url': reverse('pesan:grup', args=[g.id]),
                     'cuplikan': _cuplikan(terakhir, user, grup=True), 'belum': belum_g.get(g.id, 0),
                     'urut': waktu.isoformat(), 'waktu': label_waktu(waktu), 'ada_pesan': terakhir is not None,
                     'aktif': kunci == aktif})
    item.sort(key=lambda x: x['urut'], reverse=True)
    return item


def periksa_kiriman(post, files):
    """(isi, berkas, galat)."""
    isi = (post.get('isi') or '').strip()
    berkas = files.get('lampiran')
    if len(isi) > MAKS_ISI:
        return None, None, f'Pesan terlalu panjang (maksimal {MAKS_ISI} huruf).'
    if berkas:
        ext = os.path.splitext(berkas.name)[1].lower()
        if ext not in EKSTENSI_BOLEH:
            return None, None, 'Jenis berkas tidak diizinkan. Boleh: gambar, PDF, Word, Excel, PowerPoint, teks.'
        if berkas.size > MAKS_BERKAS:
            return None, None, 'Ukuran berkas maksimal 5 MB.'
    if not isi and not berkas:
        return None, None, 'Pesan kosong.'
    return isi, berkas, None
