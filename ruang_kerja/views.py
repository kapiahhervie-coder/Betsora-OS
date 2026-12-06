from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils import timezone
from accounts.models import Siswa
from decimal import Decimal, InvalidOperation
from django.db.models import Avg
from .models import RuangKerja, Materi, SubMateri, Pengumuman, Tugas, SubmisiTugas, AnggotaRuangKerja, MataPelajaran, Kelas, CatatanRapor, RefleksiTopik, PenilaianTopik, SoalPG, OpsiPG, JawabanPG, SoalEsai, JawabanEsai


def _bukan_staf(user):
    """True bila pengguna BUKAN staf (siswa, orang tua, atau belum login).

    Sebelumnya banyak view hanya menolak role == 'siswa', sehingga orang tua lolos
    sebagai "guru". Pemeriksaan ini menolak semua yang bukan guru/kepsek/admin.
    """
    if not user.is_authenticated:
        return True
    return not (user.is_staff_role() or user.is_superuser)


def get_kelas_siswa(user):
    if hasattr(user, 'profil_siswa'):
        return user.profil_siswa.kelas
    return None


def get_siswa_obj(user):
    return getattr(user, 'profil_siswa', None)


def is_anggota(ruang, siswa_obj):
    if not siswa_obj:
        return False
    return AnggotaRuangKerja.objects.filter(ruang_kerja=ruang, siswa=siswa_obj).exists()


@login_required
def daftar_ruang_kerja(request):
    if request.user.role == 'siswa':
        siswa_obj = get_siswa_obj(request.user)
        if siswa_obj:
            ruang_list = RuangKerja.objects.filter(anggota__siswa=siswa_obj).distinct()
        else:
            ruang_list = RuangKerja.objects.none()
        return render(request, 'ruang_kerja/daftar.html', {'ruang_list': ruang_list})
    return redirect('ruang_kerja:kelola_kelas')


@login_required
def hapus_ruang_kerja(request, ruang_id):
    ruang = get_object_or_404(RuangKerja, id=ruang_id)
    if _bukan_staf(request.user):
        messages.error(request, 'Hanya guru yang dapat menghapus ruang kerja.')
        return redirect('ruang_kerja:daftar')
    kelas_id = ruang.kelas_baru_id
    if request.method == 'POST':
        nama = f"{ruang.mapel} - {ruang.kelas_baru.label_kelas if ruang.kelas_baru else ruang.kelas}"
        ruang.delete()
        messages.success(request, f'"{nama}" berhasil dihapus.')
    if kelas_id:
        return redirect('ruang_kerja:detail_kelas', kelas_id=kelas_id)
    return redirect('ruang_kerja:kelola_kelas')


@login_required
def buat_ruang_kerja(request):
    # Alur lama (form gabungan Kelas+Mapel) digantikan: pilih Kelas dulu di kelola_kelas,
    # lalu tambah Mapel dari dalam detail_kelas.
    return redirect('ruang_kerja:kelola_kelas')


def hitung_gembok(ruang, siswa_obj):
    """
    Status gembok tiap topik untuk seorang siswa. Topik ke-N terkunci sampai topik
    ke-(N-1) selesai (semua item dilihat dan semua tugas terkait dikumpulkan).
    Gembok prasyarat nilai (MateriPrasyarat) yang sudah ada tetap berlaku berdampingan.
    Untuk guru/non-siswa (siswa_obj kosong) tidak ada topik yang terkunci.
    """
    daftar = list(ruang.materi.all())
    prev_selesai = True
    prev_judul = ''
    prev_status = None
    for idx, m in enumerate(daftar):
        m.alasan_kunci = ''
        m.syarat_prev = None
        if not siswa_obj:
            m.locked = False
            m.status = None
            continue
        m.status = m.status_selesai(siswa_obj)
        terkunci_nilai = m.is_locked_for(siswa_obj)
        terkunci_urut = idx > 0 and not prev_selesai
        m.locked = terkunci_nilai or terkunci_urut
        if terkunci_urut:
            m.alasan_kunci = 'Selesaikan topik sebelumnya (%s) terlebih dahulu: lihat semua materi dan kumpulkan tugasnya.' % prev_judul
            m.syarat_prev = prev_status
        elif terkunci_nilai:
            m.alasan_kunci = 'Selesaikan topik prasyarat terlebih dahulu untuk membuka topik ini.'
        prev_selesai = m.status['selesai'] and not m.locked
        prev_judul = m.judul
        prev_status = m.status
    return daftar


@login_required
def detail_ruang_kerja(request, ruang_id):
    ruang = get_object_or_404(RuangKerja, id=ruang_id)

    siswa_obj = None
    tugas_sudah_submit = set()
    refleksi_map = {}
    if request.user.role == 'siswa':
        siswa_obj = get_siswa_obj(request.user)
        if not is_anggota(ruang, siswa_obj):
            messages.error(request, 'Anda belum menjadi anggota ruang kerja ini.')
            return redirect('ruang_kerja:daftar')
        tugas_sudah_submit = set(
            SubmisiTugas.objects.filter(siswa=siswa_obj, tugas__ruang_kerja=ruang)
            .values_list('tugas_id', flat=True)
        )
        refleksi_map = {
            r.materi_id: r.isi
            for r in RefleksiTopik.objects.filter(materi__ruang_kerja=ruang, siswa=siswa_obj)
        }

    materi_list = hitung_gembok(ruang, siswa_obj)
    pengumuman_list = ruang.pengumuman.all()
    tugas_list = ruang.tugas.all()
    jumlah_anggota = ruang.anggota.count()

    from .models import StatusBaca
    StatusBaca.objects.update_or_create(ruang_kerja=ruang, user=request.user)

    return render(request, 'ruang_kerja/detail.html', {
        'ruang': ruang,
        'materi_list': materi_list,
        'pengumuman_list': pengumuman_list,
        'tugas_list': tugas_list,
        'siswa_obj': siswa_obj,
        'tugas_sudah_submit': tugas_sudah_submit,
        'jumlah_anggota': jumlah_anggota,
        'refleksi_map': refleksi_map,
    })


@login_required
def catat_item_dilihat(request, item_id):
    from django.http import JsonResponse
    from .models import ProgresItem
    if request.method != 'POST':
        return JsonResponse({'ok': False}, status=405)
    item = get_object_or_404(SubMateri, id=item_id)
    if request.user.role != 'siswa':
        return JsonResponse({'ok': True, 'dicatat': False})
    siswa_obj = get_siswa_obj(request.user)
    if not is_anggota(item.materi.ruang_kerja, siswa_obj):
        return JsonResponse({'ok': False}, status=403)
    for topik in hitung_gembok(item.materi.ruang_kerja, siswa_obj):
        if topik.id == item.materi_id and topik.locked:
            return JsonResponse({'ok': False, 'terkunci': True}, status=403)
    ProgresItem.objects.get_or_create(siswa=siswa_obj, sub_materi=item)
    return JsonResponse({'ok': True, 'dicatat': True})


@login_required
def tambah_materi(request, ruang_id):
    ruang = get_object_or_404(RuangKerja, id=ruang_id)
    if _bukan_staf(request.user):
        messages.error(request, 'Hanya guru yang dapat menambah materi.')
        return redirect('ruang_kerja:detail', ruang_id=ruang.id)
    if request.method == 'POST':
        Materi.objects.create(
            ruang_kerja=ruang,
            judul=request.POST.get('judul'),
            deskripsi=request.POST.get('deskripsi', ''),
            file=request.FILES.get('file'),
            diunggah_oleh=request.user,
        )
        messages.success(request, 'Materi berhasil diunggah.')
    return redirect('ruang_kerja:detail', ruang_id=ruang.id)


@login_required
def tambah_pengumuman(request, ruang_id):
    ruang = get_object_or_404(RuangKerja, id=ruang_id)
    if _bukan_staf(request.user):
        messages.error(request, 'Hanya guru yang dapat membuat pengumuman.')
        return redirect('ruang_kerja:detail', ruang_id=ruang.id)
    if request.method == 'POST':
        Pengumuman.objects.create(
            ruang_kerja=ruang,
            isi=request.POST.get('isi'),
            diposting_oleh=request.user
        )
        messages.success(request, 'Pengumuman berhasil diposting.')
    return redirect('ruang_kerja:detail', ruang_id=ruang.id)


def _materi_dari_form(request, ruang):
    """Ambil topik (Materi) dari isian form tugas; hanya topik milik ruang kerja ini yang diterima."""
    materi_id = request.POST.get('materi')
    if not materi_id:
        return None
    return Materi.objects.filter(id=materi_id, ruang_kerja=ruang).first()


def _simpan_soal_esai(request, tugas):
    """Sinkronkan daftar pertanyaan esai dengan isian form (soal_id[] dan pertanyaan[] berpasangan).
    Baris yang dihapus guru (tidak dikirim, atau teksnya dikosongkan) ikut dihapus beserta jawabannya."""
    if tugas.jenis != 'esai':
        return
    ids = request.POST.getlist('soal_id')
    teks = request.POST.getlist('pertanyaan')
    ada = {s.id: s for s in tugas.soal_esai.all()}
    dipakai = set()
    urutan = 0
    for sid, t in zip(ids, teks):
        t = (t or '').strip()
        if not t:
            continue
        urutan += 1
        soal = ada.get(int(sid)) if sid.isdigit() else None
        if soal:
            soal.pertanyaan = t
            soal.urutan = urutan
            soal.save(update_fields=['pertanyaan', 'urutan'])
            dipakai.add(soal.id)
        else:
            dipakai.add(SoalEsai.objects.create(tugas=tugas, pertanyaan=t, urutan=urutan).id)
    for sid, soal in ada.items():
        if sid not in dipakai:
            soal.delete()


@login_required
def tambah_tugas(request, ruang_id):
    ruang = get_object_or_404(RuangKerja, id=ruang_id)
    if _bukan_staf(request.user):
        messages.error(request, 'Hanya guru yang dapat membuat tugas.')
        return redirect('ruang_kerja:detail', ruang_id=ruang.id)
    if request.method == 'POST':
        jenis = request.POST.get('jenis', 'esai')
        tugas = Tugas.objects.create(
            ruang_kerja=ruang,
            jenis=jenis,
            judul=request.POST.get('judul'),
            instruksi=request.POST.get('instruksi'),
            nilai_maksimal=int(request.POST.get('nilai_maksimal', 100)),
            deadline=request.POST.get('deadline') or None,
            lampiran=request.FILES.get('lampiran'),
            dibuat_oleh=request.user,
            materi=_materi_dari_form(request, ruang),
        )
        _simpan_soal_esai(request, tugas)
        messages.success(request, 'Tugas berhasil dibuat.')
        if jenis == 'pilihan_ganda':
            return redirect('ruang_kerja:kelola_soal', tugas_id=tugas.id)
    return redirect('ruang_kerja:detail', ruang_id=ruang.id)


@login_required
def edit_tugas(request, tugas_id):
    tugas = get_object_or_404(Tugas, id=tugas_id)
    ruang = tugas.ruang_kerja
    if _bukan_staf(request.user):
        messages.error(request, 'Hanya guru yang dapat mengedit tugas.')
        return redirect('ruang_kerja:detail_tugas', tugas_id=tugas.id)
    if request.method == 'POST':
        judul = request.POST.get('judul', '').strip()
        if not judul:
            messages.error(request, 'Judul tidak boleh kosong.')
            return redirect('ruang_kerja:edit_tugas', tugas_id=tugas.id)
        tugas.judul = judul[:150]
        tugas.instruksi = request.POST.get('instruksi', '').strip()
        tugas.deadline = request.POST.get('deadline') or None
        try:
            tugas.nilai_maksimal = int(request.POST.get('nilai_maksimal', 100))
        except ValueError:
            tugas.nilai_maksimal = 100
        if request.FILES.get('lampiran'):
            tugas.lampiran = request.FILES['lampiran']
        elif request.POST.get('hapus_lampiran'):
            tugas.lampiran = None
        if 'materi' in request.POST:
            tugas.materi = _materi_dari_form(request, ruang)
        tugas.save()
        _simpan_soal_esai(request, tugas)
        messages.success(request, 'Tugas berhasil diperbarui.')
        return redirect('ruang_kerja:detail', ruang_id=ruang.id)
    return render(request, 'ruang_kerja/edit_tugas.html', {
        'tugas': tugas, 'ruang': ruang, 'materi_list': ruang.materi.all(),
        'soal_esai': tugas.soal_esai.all() if tugas.jenis == 'esai' else [],
    })


@login_required
def hapus_tugas(request, tugas_id):
    tugas = get_object_or_404(Tugas, id=tugas_id)
    ruang_id = tugas.ruang_kerja.id
    if not _bukan_staf(request.user) and request.method == 'POST':
        tugas.delete()
        messages.success(request, 'Tugas berhasil dihapus.')
    return redirect('ruang_kerja:detail', ruang_id=ruang_id)


@login_required
def detail_tugas(request, tugas_id):
    tugas = get_object_or_404(Tugas, id=tugas_id)
    ruang = tugas.ruang_kerja

    if request.user.role == 'siswa':
        siswa_obj = get_siswa_obj(request.user)
        if not is_anggota(ruang, siswa_obj):
            messages.error(request, 'Anda tidak memiliki akses.')
            return redirect('ruang_kerja:daftar')
        submisi = tugas.get_submisi(siswa_obj)
        if tugas.jenis == 'kreasi':
            from kreasi.views import kerjakan_kreasi
            return kerjakan_kreasi(request, tugas, ruang, siswa_obj, submisi)

        if tugas.jenis == 'pilihan_ganda':
            soal_list = tugas.soal_pg.prefetch_related('opsi').all()
            jawaban_lama = {j.soal_id: j.opsi_dipilih_id for j in JawabanPG.objects.filter(siswa=siswa_obj, soal__tugas=tugas)}
            terkunci = bool(submisi) and not submisi.boleh_ulang
            if request.method == 'POST' and not terkunci:
                benar = 0
                total = soal_list.count()
                for soal in soal_list:
                    opsi_id = request.POST.get(f'soal_{soal.id}')
                    if opsi_id:
                        opsi = get_object_or_404(OpsiPG, id=opsi_id, soal=soal)
                        JawabanPG.objects.update_or_create(
                            soal=soal, siswa=siswa_obj,
                            defaults={'opsi_dipilih': opsi}
                        )
                        if opsi.is_benar:
                            benar += 1
                nilai_akhir = round((benar / total) * tugas.nilai_maksimal, 1) if total else 0
                SubmisiTugas.objects.update_or_create(
                    tugas=tugas, siswa=siswa_obj,
                    defaults={'nilai': nilai_akhir, 'teks_jawaban': f'Kuis: {benar}/{total} benar', 'boleh_ulang': False}
                )
                messages.success(request, f'Kuis selesai! Skor: {nilai_akhir}/{tugas.nilai_maksimal}')
                return redirect('ruang_kerja:detail_tugas', tugas_id=tugas.id)
            return render(request, 'ruang_kerja/kerjakan_kuis.html', {
                'tugas': tugas, 'ruang': ruang, 'soal_list': soal_list,
                'jawaban_lama': jawaban_lama, 'submisi': submisi, 'terkunci': terkunci,
            })

        boleh_kirim = (not submisi) or submisi.boleh_ulang
        soal_esai = list(tugas.soal_esai.all()) if tugas.jenis == 'esai' else []
        if soal_esai and request.method == 'POST' and boleh_kirim:
            jawab = {s.id: (request.POST.get(f'jawaban_{s.id}', '') or '').strip() for s in soal_esai}
            if not any(jawab.values()) and not request.FILES.get('file_jawaban'):
                messages.error(request, 'Isi minimal satu jawaban sebelum mengumpulkan.')
                return redirect('ruang_kerja:detail_tugas', tugas_id=tugas.id)
            gabungan = '\n\n'.join(f'{n}. {jawab[s.id]}' for n, s in enumerate(soal_esai, 1) if jawab[s.id])
            if submisi:
                submisi.teks_jawaban = gabungan
                if request.FILES.get('file_jawaban'):
                    submisi.file_jawaban = request.FILES.get('file_jawaban')
                submisi.boleh_ulang = False
                submisi.nilai = None
                submisi.feedback = ''
                submisi.save()
            else:
                submisi = SubmisiTugas.objects.create(
                    tugas=tugas, siswa=siswa_obj, teks_jawaban=gabungan,
                    file_jawaban=request.FILES.get('file_jawaban'),
                )
            for s in soal_esai:
                JawabanEsai.objects.update_or_create(submisi=submisi, soal=s, defaults={'teks': jawab[s.id], 'insight': ''})
            messages.success(request, 'Tugas berhasil dikumpulkan!')
            return redirect('ruang_kerja:detail_tugas', tugas_id=tugas.id)
        if request.method == 'POST' and boleh_kirim:
            if submisi:
                submisi.teks_jawaban = request.POST.get('teks_jawaban', '')
                if request.FILES.get('file_jawaban'):
                    submisi.file_jawaban = request.FILES.get('file_jawaban')
                submisi.boleh_ulang = False
                submisi.nilai = None
                submisi.feedback = ''
                submisi.save()
            else:
                SubmisiTugas.objects.create(
                    tugas=tugas,
                    siswa=siswa_obj,
                    teks_jawaban=request.POST.get('teks_jawaban', ''),
                    file_jawaban=request.FILES.get('file_jawaban'),
                )
            messages.success(request, 'Tugas berhasil dikumpulkan!')
            return redirect('ruang_kerja:detail_tugas', tugas_id=tugas.id)
        lama = {j.soal_id: j for j in submisi.jawaban_esai.all()} if submisi else {}
        rincian = [{'soal': s, 'nomor': n, 'jawaban': lama.get(s.id)} for n, s in enumerate(soal_esai, 1)]
        return render(request, 'ruang_kerja/detail_tugas_siswa.html', {
            'tugas': tugas, 'ruang': ruang, 'submisi': submisi, 'boleh_kirim': boleh_kirim,
            'rincian': rincian, 'ada_jawaban_esai': bool(lama),
        })

    if tugas.jenis == 'kreasi':
        from kreasi.views import daftar_karya_guru
        return daftar_karya_guru(request, tugas, ruang)

    # Guru - lihat semua submisi
    submisi_list = tugas.submisi.select_related('siswa').prefetch_related('jawaban_esai').all()
    soal_esai = list(tugas.soal_esai.all()) if tugas.jenis == 'esai' else []
    for sub in submisi_list:
        jw = {j.soal_id: j for j in sub.jawaban_esai.all()}
        # Pengumpulan lama (sebelum tugas punya pertanyaan) tetap tampil sebagai satu jawaban utuh.
        sub.rincian = [{'soal': s, 'nomor': n, 'jawaban': jw.get(s.id)} for n, s in enumerate(soal_esai, 1)] if jw else []
    return render(request, 'ruang_kerja/detail_tugas_guru.html', {
        'soal_esai': soal_esai,
        'tugas': tugas, 'ruang': ruang, 'submisi_list': submisi_list,
    })


@login_required
def nilai_submisi(request, submisi_id):
    submisi = get_object_or_404(SubmisiTugas, id=submisi_id)
    if _bukan_staf(request.user):
        messages.error(request, 'Hanya guru yang dapat memberi nilai.')
        return redirect('ruang_kerja:daftar')
    if request.method == 'POST':
        mentah = (request.POST.get('nilai') or '').strip().replace(',', '.')
        if mentah:
            try:
                nilai = Decimal(mentah)
            except InvalidOperation:
                messages.error(request, 'Nilai harus berupa angka.')
                return redirect('ruang_kerja:detail_tugas', tugas_id=submisi.tugas.id)
            if nilai < 0 or nilai > submisi.tugas.nilai_maksimal:
                messages.error(request, f'Nilai harus antara 0 dan {submisi.tugas.nilai_maksimal}.')
                return redirect('ruang_kerja:detail_tugas', tugas_id=submisi.tugas.id)
            submisi.nilai = nilai
        else:
            submisi.nilai = None
        submisi.feedback = request.POST.get('feedback', '')
        submisi.dinilai_pada = timezone.now()
        submisi.save()
        for j in submisi.jawaban_esai.all():
            kunci = f'insight_{j.soal_id}'
            if kunci in request.POST:
                j.insight = request.POST.get(kunci, '').strip()
                j.save(update_fields=['insight'])
        messages.success(request, f'Nilai untuk {submisi.siswa.nama} berhasil disimpan.')
    return redirect('ruang_kerja:detail_tugas', tugas_id=submisi.tugas.id)


@login_required
def daftar_diskusi(request, ruang_id):
    from .models import PesanChat
    ruang = get_object_or_404(RuangKerja, id=ruang_id)
    if request.user.role == 'siswa':
        siswa_obj = get_siswa_obj(request.user)
        if not is_anggota(ruang, siswa_obj):
            messages.error(request, 'Anda tidak memiliki akses.')
            return redirect('ruang_kerja:daftar')
    if request.method == 'POST':
        isi = request.POST.get('isi', '').strip()
        if isi:
            PesanChat.objects.create(
                ruang_kerja=ruang,
                isi=isi,
                dikirim_oleh=request.user,
            )
        return redirect('ruang_kerja:daftar_diskusi', ruang_id=ruang.id)
    pesan_list = ruang.pesan_chat.select_related('dikirim_oleh').all()

    daftar_peserta_qs = AnggotaRuangKerja.objects.filter(ruang_kerja=ruang).select_related('siswa')
    daftar_peserta = [a.siswa.nama for a in daftar_peserta_qs]
    if ruang.guru:
        daftar_peserta.append(ruang.guru.get_full_name() or ruang.guru.username)

    return render(request, 'ruang_kerja/diskusi.html', {'ruang': ruang, 'pesan_list': pesan_list, 'daftar_peserta': daftar_peserta})


@login_required
def video_call(request, ruang_id):
    ruang = get_object_or_404(RuangKerja, id=ruang_id)
    if request.user.role == "siswa":
        siswa_obj = get_siswa_obj(request.user)
        if not is_anggota(ruang, siswa_obj):
            messages.error(request, "Anda tidak memiliki akses.")
            return redirect("ruang_kerja:daftar")
    nama_ruangan = f"SakalaLC-{ruang.mapel}-Kelas{ruang.kelas}-{ruang.id}".replace(" ", "")
    return render(request, "ruang_kerja/video_call.html", {"ruang": ruang, "nama_ruangan": nama_ruangan})


@login_required
def detail_diskusi(request, diskusi_id):
    return redirect('ruang_kerja:daftar')


@login_required
def hapus_materi(request, materi_id):
    materi = get_object_or_404(Materi, id=materi_id)
    ruang_id = materi.ruang_kerja.id
    if _bukan_staf(request.user):
        messages.error(request, 'Hanya guru yang dapat menghapus materi.')
        return redirect('ruang_kerja:detail', ruang_id=ruang_id)
    if request.method == 'POST':
        materi.delete()
        messages.success(request, 'Materi berhasil dihapus.')
    return redirect('ruang_kerja:detail', ruang_id=ruang_id)


@login_required
def duplikat_materi(request, materi_id):
    materi = get_object_or_404(Materi, id=materi_id)
    ruang_id = materi.ruang_kerja.id
    if _bukan_staf(request.user):
        messages.error(request, 'Hanya guru yang dapat menduplikat materi.')
        return redirect('ruang_kerja:detail', ruang_id=ruang_id)
    if request.method == 'POST':
        urutan_baru = materi.ruang_kerja.materi.count()
        Materi.objects.create(
            ruang_kerja=materi.ruang_kerja,
            judul=f"{materi.judul} (Salinan)",
            deskripsi=materi.deskripsi,
            link_url=materi.link_url,
            video_url=materi.video_url,
            urutan=urutan_baru,
            diunggah_oleh=request.user,
        )
        messages.success(request, 'Materi berhasil diduplikat.')
    return redirect('ruang_kerja:detail', ruang_id=ruang_id)


@login_required
def tambah_topik(request, ruang_id):
    ruang = get_object_or_404(RuangKerja, id=ruang_id)
    if _bukan_staf(request.user):
        return redirect('ruang_kerja:detail', ruang_id=ruang_id)
    if request.method == 'POST':
        judul = request.POST.get('judul', '').strip()
        if judul:
            urutan = ruang.materi.count()
            Materi.objects.create(
                ruang_kerja=ruang,
                judul=judul,
                deskripsi=request.POST.get('deskripsi', ''),
                urutan=urutan,
                diunggah_oleh=request.user,
            )
    return redirect('ruang_kerja:detail', ruang_id=ruang_id)


@login_required
def hapus_topik(request, materi_id):
    materi = get_object_or_404(Materi, id=materi_id)
    ruang_id = materi.ruang_kerja.id
    if not _bukan_staf(request.user) and request.method == 'POST':
        materi.delete()
    return redirect('ruang_kerja:detail', ruang_id=ruang_id)


@login_required
def simpan_refleksi(request, materi_id):
    materi = get_object_or_404(Materi, id=materi_id)
    ruang = materi.ruang_kerja
    if request.user.is_staff_role():
        messages.error(request, 'Hanya siswa yang dapat mengisi refleksi.')
        return redirect('ruang_kerja:detail', ruang_id=ruang.id)
    siswa_obj = get_siswa_obj(request.user)
    if not siswa_obj or not is_anggota(ruang, siswa_obj):
        messages.error(request, 'Anda tidak memiliki akses ke ruang kerja ini.')
        return redirect('ruang_kerja:daftar')
    if request.method == 'POST':
        isi = request.POST.get('isi_refleksi', '').strip()
        RefleksiTopik.objects.update_or_create(
            materi=materi, siswa=siswa_obj,
            defaults={'isi': isi}
        )
        messages.success(request, f'Refleksi untuk topik "{materi.judul}" berhasil disimpan.')
    return redirect('ruang_kerja:detail', ruang_id=ruang.id)


@login_required
def penilaian_topik(request, materi_id):
    materi = get_object_or_404(Materi, id=materi_id)
    ruang = materi.ruang_kerja
    if _bukan_staf(request.user):
        messages.error(request, 'Hanya guru yang dapat mengisi penilaian.')
        return redirect('ruang_kerja:detail', ruang_id=ruang.id)

    anggota_list = AnggotaRuangKerja.objects.filter(ruang_kerja=ruang).select_related('siswa').order_by('siswa__nama')

    formatif_map = {}
    sumatif_map = {}
    remedial_map = {}
    for p in PenilaianTopik.objects.filter(materi=materi).order_by('dibuat_pada'):
        if p.jenis == 'formatif':
            formatif_map.setdefault(p.siswa_id, []).append(p)
        elif p.jenis == 'sumatif':
            sumatif_map[p.siswa_id] = p
        elif p.jenis == 'remedial':
            remedial_map[p.siswa_id] = p

    refleksi_map = {
        r.siswa_id: r.isi
        for r in RefleksiTopik.objects.filter(materi=materi)
    }

    data = []
    for a in anggota_list:
        formatif_list = formatif_map.get(a.siswa_id, [])
        rata2_formatif = None
        nilai_formatif = [f.nilai for f in formatif_list if f.nilai is not None]
        if nilai_formatif:
            rata2_formatif = round(sum(nilai_formatif) / len(nilai_formatif), 1)
        data.append({
            'siswa': a.siswa,
            'formatif_list': formatif_list,
            'rata2_formatif': rata2_formatif,
            'sumatif': sumatif_map.get(a.siswa_id),
            'remedial': remedial_map.get(a.siswa_id),
            'refleksi': refleksi_map.get(a.siswa_id, ''),
        })

    return render(request, 'ruang_kerja/penilaian_topik.html', {
        'ruang': ruang,
        'materi': materi,
        'data': data,
    })


@login_required
def simpan_penilaian_topik(request, materi_id, siswa_id):
    """Simpan nilai Sumatif & Remedial (satu nilai per siswa per topik)."""
    materi = get_object_or_404(Materi, id=materi_id)
    ruang = materi.ruang_kerja
    siswa = get_object_or_404(Siswa, id=siswa_id)
    if _bukan_staf(request.user):
        messages.error(request, 'Hanya guru yang dapat mengisi penilaian.')
        return redirect('ruang_kerja:detail', ruang_id=ruang.id)
    if request.method == 'POST':
        for jenis in ['sumatif', 'remedial']:
            nilai = request.POST.get(f'nilai_{jenis}', '').strip()
            catatan = request.POST.get(f'catatan_{jenis}', '').strip()
            if nilai or catatan:
                existing = PenilaianTopik.objects.filter(materi=materi, siswa=siswa, jenis=jenis).first()
                if existing:
                    existing.nilai = nilai or None
                    existing.catatan = catatan
                    existing.dinilai_oleh = request.user
                    existing.save()
                else:
                    PenilaianTopik.objects.create(
                        materi=materi, siswa=siswa, jenis=jenis,
                        nilai=nilai or None, catatan=catatan, dinilai_oleh=request.user,
                    )
        messages.success(request, f'Penilaian {siswa.nama} untuk topik "{materi.judul}" disimpan.')
    return redirect('ruang_kerja:penilaian_topik', materi_id=materi.id)


@login_required
def tambah_formatif(request, materi_id, siswa_id):
    """Tambah satu entri baru nilai Formatif (boleh berkali-kali)."""
    materi = get_object_or_404(Materi, id=materi_id)
    ruang = materi.ruang_kerja
    siswa = get_object_or_404(Siswa, id=siswa_id)
    if _bukan_staf(request.user):
        messages.error(request, 'Hanya guru yang dapat mengisi penilaian.')
        return redirect('ruang_kerja:detail', ruang_id=ruang.id)
    if request.method == 'POST':
        nilai = request.POST.get('nilai_formatif', '').strip()
        catatan = request.POST.get('catatan_formatif', '').strip()
        if nilai or catatan:
            PenilaianTopik.objects.create(
                materi=materi, siswa=siswa, jenis='formatif',
                nilai=nilai or None, catatan=catatan, dinilai_oleh=request.user,
            )
            messages.success(request, f'Nilai formatif baru untuk {siswa.nama} ditambahkan.')
        else:
            messages.info(request, 'Isi nilai atau catatan dulu sebelum menambahkan.')
    return redirect('ruang_kerja:penilaian_topik', materi_id=materi.id)


@login_required
def hapus_formatif(request, penilaian_id):
    p = get_object_or_404(PenilaianTopik, id=penilaian_id, jenis='formatif')
    materi_id = p.materi_id
    if not _bukan_staf(request.user) and request.method == 'POST':
        p.delete()
        messages.success(request, 'Nilai formatif dihapus.')
    return redirect('ruang_kerja:penilaian_topik', materi_id=materi_id)


def _kelola_suara_slide(request, item):
    """Simpan atau hapus rekaman suara satu slide. Dipanggil dari edit_item lewat fetch (balasan JSON)."""
    import glob
    import os
    from django.http import JsonResponse
    aksi = request.POST.get('aksi')
    try:
        nomor = int(request.POST.get('nomor', ''))
    except ValueError:
        return JsonResponse({'ok': False, 'pesan': 'Nomor slide tidak valid.'}, status=400)
    if nomor < 1 or nomor > len(item.get_slides()):
        return JsonResponse({'ok': False, 'pesan': 'Slide tidak ditemukan.'}, status=400)
    folder = item.folder_slide()
    if aksi == 'hapus_suara':
        for lama in glob.glob(os.path.join(folder, 'suara-%03d.*' % nomor)):
            os.remove(lama)
        return JsonResponse({'ok': True})
    berkas = request.FILES.get('suara')
    if not berkas:
        return JsonResponse({'ok': False, 'pesan': 'Tidak ada rekaman yang dikirim.'}, status=400)
    if berkas.size > 20 * 1024 * 1024:
        return JsonResponse({'ok': False, 'pesan': 'Rekaman terlalu besar (maksimum 20 MB).'}, status=400)
    tipe = (berkas.content_type or '').split(';')[0].strip().lower()
    peta_ekstensi = {'audio/webm': '.webm', 'video/webm': '.webm', 'audio/ogg': '.ogg', 'audio/mp4': '.m4a',
                     'video/mp4': '.m4a', 'audio/mpeg': '.mp3', 'audio/wav': '.wav', 'audio/x-wav': '.wav'}
    ekstensi = peta_ekstensi.get(tipe)
    if not ekstensi:
        return JsonResponse({'ok': False, 'pesan': 'Format rekaman tidak didukung (%s).' % (tipe or 'tidak diketahui')}, status=400)
    os.makedirs(folder, exist_ok=True)
    for lama in glob.glob(os.path.join(folder, 'suara-%03d.*' % nomor)):
        os.remove(lama)
    nama = 'suara-%03d%s' % (nomor, ekstensi)
    with open(os.path.join(folder, nama), 'wb') as f:
        for potongan in berkas.chunks():
            f.write(potongan)
    from django.conf import settings
    return JsonResponse({'ok': True, 'url': '%sslides/item_%d/%s' % (settings.MEDIA_URL, item.pk, nama)})


def _kelola_unduh_slide(request, item):
    """Simpan izin unduh (PDF/Video) lalu buat atau hapus filenya. Balasan JSON."""
    from django.http import JsonResponse
    from . import slide_unduh
    if not item.get_slides():
        return JsonResponse({'ok': False, 'pesan': 'Item ini belum punya slide.'}, status=400)
    pdf = request.POST.get('pdf', '')
    video = request.POST.get('video', '')
    try:
        pesan, galat = slide_unduh.terapkan(item.folder_slide(), pdf, video)
    except Exception as e:
        return JsonResponse({'ok': False, 'pesan': 'Gagal: %s' % e}, status=500)
    info = slide_unduh.info(item.folder_slide())
    if not (pdf or video):
        pesan = ['Unduhan dimatikan. Siswa tidak melihat tombol unduh.']
    return JsonResponse({'ok': not galat, 'pesan': ' '.join(pesan + galat), 'info': info})


def _buat_slide_item(request, item):
    """Ubah file PowerPoint milik item menjadi gambar slide. Galat ditampilkan ke guru sebagai pesan."""
    from .slide_konversi import konversi_pptx, KonversiSlideError
    if not item.file:
        messages.warning(request, 'Jenis Slide dipilih, tetapi belum ada file PowerPoint yang diunggah.')
        return
    try:
        konversi_pptx(item.file.path, item.folder_slide())
    except KonversiSlideError as e:
        messages.error(request, 'Item tersimpan, tetapi slide belum dibuat. %s' % e)
    try:   # ambil video tertanam supaya bisa diputar di penampil slide
        import os
        from .slide_video import ekstrak_video
        if os.path.isdir(item.folder_slide()):
            ekstrak_video(item.file.path, item.folder_slide())
    except Exception:
        pass


@login_required
def tambah_item(request, materi_id):
    from .models import SubMateri
    materi = get_object_or_404(Materi, id=materi_id)
    ruang = materi.ruang_kerja
    if _bukan_staf(request.user):
        return redirect('ruang_kerja:detail', ruang_id=ruang.id)
    if request.method == 'POST':
        urutan = materi.sub_materi.count()
        item = SubMateri.objects.create(
            materi=materi,
            judul=request.POST.get('judul', ''),
            deskripsi=request.POST.get('deskripsi', ''),
            file=request.FILES.get('file'),
            link_url=request.POST.get('link_url') or None,
            video_url=request.POST.get('video_url') or None,
            urutan=urutan,
        )
        if request.POST.get('jenis_item') == 'slide':
            _buat_slide_item(request, item)
        messages.success(request, 'Item berhasil ditambahkan.')
        return redirect('ruang_kerja:detail', ruang_id=ruang.id)
    return render(request, 'ruang_kerja/tambah_item.html', {
        'materi': materi,
        'ruang': ruang,
    })


@login_required
def edit_item(request, item_id):
    from .models import SubMateri
    item = get_object_or_404(SubMateri, id=item_id)
    materi = item.materi
    ruang = materi.ruang_kerja
    if _bukan_staf(request.user):
        return redirect('ruang_kerja:detail', ruang_id=ruang.id)
    if request.method == 'POST':
        if request.POST.get('aksi') == 'simpan_unduh':
            return _kelola_unduh_slide(request, item)
        if request.POST.get('aksi') in ('simpan_suara', 'hapus_suara'):
            return _kelola_suara_slide(request, item)
        item.judul = request.POST.get('judul', '')
        item.deskripsi = request.POST.get('deskripsi', '')
        file_baru = request.FILES.get('file')
        if file_baru:
            item.file = file_baru
        item.link_url = request.POST.get('link_url') or None
        item.video_url = request.POST.get('video_url') or None
        item.save()
        jenis = request.POST.get('jenis_item')
        if jenis == 'slide':
            if file_baru or not item.get_slides():
                _buat_slide_item(request, item)
        elif jenis == 'materi':
            item.hapus_slide()
        messages.success(request, 'Item berhasil diperbarui.')
        return redirect('ruang_kerja:detail', ruang_id=ruang.id)
    return render(request, 'ruang_kerja/tambah_item.html', {
        'materi': materi,
        'ruang': ruang,
        'item': item,
    })


@login_required
def hapus_item(request, item_id):
    from .models import SubMateri
    item = get_object_or_404(SubMateri, id=item_id)
    ruang_id = item.materi.ruang_kerja.id
    if not _bukan_staf(request.user) and request.method == 'POST':
        item.delete()
    return redirect('ruang_kerja:detail', ruang_id=ruang_id)


# ============================================================
# ANGGOTA RUANG KERJA (gaya Teams: guru pilih siswa terdaftar)
# ============================================================

@login_required
def kelola_anggota(request, ruang_id):
    ruang = get_object_or_404(RuangKerja, id=ruang_id)
    if _bukan_staf(request.user):
        messages.error(request, 'Hanya guru yang dapat mengelola anggota.')
        return redirect('ruang_kerja:detail', ruang_id=ruang.id)

    q = request.GET.get('q', '').strip()
    kelas_filter = request.GET.get('kelas', ruang.kelas)

    anggota_list = AnggotaRuangKerja.objects.filter(ruang_kerja=ruang).select_related('siswa').order_by('siswa__nama')
    anggota_ids = anggota_list.values_list('siswa_id', flat=True)

    calon_siswa = Siswa.objects.filter(aktif=True).exclude(id__in=anggota_ids)
    if kelas_filter:
        calon_siswa = calon_siswa.filter(kelas=kelas_filter)
    if q:
        calon_siswa = calon_siswa.filter(nama__icontains=q)
    calon_siswa = calon_siswa.order_by('nama')

    kelas_list = Siswa.objects.values_list('kelas', flat=True).distinct().order_by('kelas')

    return render(request, 'ruang_kerja/anggota.html', {
        'ruang': ruang,
        'anggota_list': anggota_list,
        'calon_siswa': calon_siswa,
        'kelas_list': kelas_list,
        'kelas_filter': kelas_filter,
        'q': q,
    })


@login_required
def tambah_anggota(request, ruang_id):
    ruang = get_object_or_404(RuangKerja, id=ruang_id)
    if _bukan_staf(request.user):
        messages.error(request, 'Hanya guru yang dapat menambah anggota.')
        return redirect('ruang_kerja:detail', ruang_id=ruang.id)
    if request.method == 'POST':
        siswa_ids = request.POST.getlist('siswa_ids')
        ditambah = 0
        for sid in siswa_ids:
            siswa = Siswa.objects.filter(id=sid).first()
            if siswa:
                _, created = AnggotaRuangKerja.objects.get_or_create(
                    ruang_kerja=ruang, siswa=siswa,
                    defaults={'ditambahkan_oleh': request.user}
                )
                if created:
                    ditambah += 1
        if ditambah:
            messages.success(request, f'{ditambah} siswa berhasil ditambahkan ke ruang kerja.')
        else:
            messages.info(request, 'Tidak ada siswa baru yang dipilih.')
    return redirect('ruang_kerja:kelola_anggota', ruang_id=ruang.id)


@login_required
def hapus_anggota(request, anggota_id):
    anggota = get_object_or_404(AnggotaRuangKerja, id=anggota_id)
    ruang_id = anggota.ruang_kerja.id
    if not _bukan_staf(request.user) and request.method == 'POST':
        nama = anggota.siswa.nama
        anggota.delete()
        messages.success(request, f'{nama} dikeluarkan dari ruang kerja.')
    return redirect('ruang_kerja:kelola_anggota', ruang_id=ruang_id)


# ============================================================
# KELOLA MATA PELAJARAN (guru menentukan daftar mapel sendiri)
# ============================================================

@login_required
def kelola_mapel(request):
    if _bukan_staf(request.user):
        messages.error(request, 'Hanya guru yang dapat mengelola mata pelajaran.')
        return redirect('ruang_kerja:daftar')
    mapel_list = MataPelajaran.objects.all()
    return render(request, 'ruang_kerja/kelola_mapel.html', {'mapel_list': mapel_list})


@login_required
def tambah_mapel(request):
    if _bukan_staf(request.user):
        messages.error(request, 'Hanya guru yang dapat menambah mata pelajaran.')
        return redirect('ruang_kerja:daftar')
    if request.method == 'POST':
        nama = request.POST.get('nama', '').strip()
        if nama:
            _, created = MataPelajaran.objects.get_or_create(
                nama=nama, defaults={'dibuat_oleh': request.user}
            )
            if created:
                messages.success(request, f'Mata pelajaran "{nama}" berhasil ditambahkan.')
            else:
                messages.info(request, f'Mata pelajaran "{nama}" sudah ada.')
    return redirect('ruang_kerja:kelola_mapel')


@login_required
def hapus_mapel(request, mapel_id):
    mapel = get_object_or_404(MataPelajaran, id=mapel_id)
    if not _bukan_staf(request.user) and request.method == 'POST':
        if RuangKerja.objects.filter(mapel=mapel.nama).exists():
            messages.error(request, f'"{mapel.nama}" tidak bisa dihapus karena masih dipakai di ruang kerja yang ada.')
        else:
            mapel.delete()
            messages.success(request, f'Mata pelajaran "{mapel.nama}" dihapus.')
    return redirect('ruang_kerja:kelola_mapel')

@login_required
def kelola_kelas(request):
    if _bukan_staf(request.user):
        messages.error(request, 'Hanya guru yang dapat mengelola kelas.')
        return redirect('ruang_kerja:daftar')
    kelas_qs = Kelas.objects.all()
    return render(request, 'ruang_kerja/kelola_kelas.html', {'kelas_qs': kelas_qs})


@login_required
def tambah_kelas(request):
    if _bukan_staf(request.user):
        messages.error(request, 'Hanya guru yang dapat menambah kelas.')
        return redirect('ruang_kerja:daftar')
    if request.method == 'POST':
        nama = request.POST.get('nama', '').strip()
        if nama:
            _, created = Kelas.objects.get_or_create(nama=nama)
            if created:
                messages.success(request, f'Kelas "{nama}" berhasil ditambahkan.')
            else:
                messages.info(request, f'Kelas "{nama}" sudah ada.')
    return redirect('ruang_kerja:kelola_kelas')


@login_required
def edit_kelas(request, kelas_id):
    kelas_obj = get_object_or_404(Kelas, id=kelas_id)
    if _bukan_staf(request.user):
        messages.error(request, 'Hanya guru yang dapat mengubah kelas.')
        return redirect('ruang_kerja:kelola_kelas')
    if request.method == 'POST':
        nama = request.POST.get('nama', '').strip()
        if not nama:
            messages.error(request, 'Nama kelas tidak boleh kosong.')
        elif nama == kelas_obj.nama:
            pass
        elif Kelas.objects.filter(nama__iexact=nama).exclude(id=kelas_obj.id).exists():
            messages.error(request, f'Kelas "{nama}" sudah ada.')
        else:
            lama = kelas_obj.label_kelas
            kelas_obj.nama = nama
            kelas_obj.save(update_fields=['nama'])
            RuangKerja.objects.filter(kelas_baru=kelas_obj).update(kelas=nama)
            messages.success(request, f'Kelas "{lama}" diubah menjadi "{kelas_obj.label_kelas}".')
    return redirect('ruang_kerja:kelola_kelas')


@login_required
def hapus_kelas(request, kelas_id):
    kelas_obj = get_object_or_404(Kelas, id=kelas_id)
    if _bukan_staf(request.user):
        messages.error(request, 'Hanya guru yang dapat menghapus kelas.')
        return redirect('ruang_kerja:kelola_kelas')
    if request.method == 'POST':
        pemakai = list(RuangKerja.objects.filter(kelas_baru=kelas_obj).values_list('mapel', flat=True))
        if pemakai:
            daftar = ', '.join(pemakai[:5]) + (f' dan {len(pemakai) - 5} lainnya' if len(pemakai) > 5 else '')
            messages.error(request, f'"{kelas_obj.label_kelas}" tidak bisa dihapus karena masih dipakai ruang kerja: {daftar}. Hapus ruang kerja itu dulu di halaman kelasnya.')
        else:
            kelas_obj.delete()
            messages.success(request, f'Kelas "{kelas_obj.label_kelas}" dihapus.')
    return redirect('ruang_kerja:kelola_kelas')

@login_required
def detail_kelas(request, kelas_id):
    kelas_obj = get_object_or_404(Kelas, id=kelas_id)
    if request.user.role == 'siswa':
        siswa_obj = get_siswa_obj(request.user)
        if siswa_obj:
            ruang_list = RuangKerja.objects.filter(kelas_baru=kelas_obj, anggota__siswa=siswa_obj).distinct()
        else:
            ruang_list = RuangKerja.objects.none()
    else:
        ruang_list = RuangKerja.objects.filter(kelas_baru=kelas_obj)
    return render(request, 'ruang_kerja/detail_kelas.html', {'kelas_obj': kelas_obj, 'ruang_list': ruang_list})


@login_required
def tambah_mapel_kelas(request, kelas_id):
    kelas_obj = get_object_or_404(Kelas, id=kelas_id)
    if _bukan_staf(request.user):
        messages.error(request, 'Hanya guru yang dapat menambah mata pelajaran.')
        return redirect('ruang_kerja:detail_kelas', kelas_id=kelas_obj.id)
    mapel_list = MataPelajaran.objects.all()
    if request.method == 'POST':
        mapel = request.POST.get('mapel', '').strip()
        if not mapel:
            messages.error(request, 'Nama mata pelajaran tidak boleh kosong.')
        elif RuangKerja.objects.filter(mapel=mapel, kelas_baru=kelas_obj).exists():
            messages.error(request, f'Mata pelajaran "{mapel}" sudah ada di {kelas_obj.label_kelas}.')
        else:
            MataPelajaran.objects.get_or_create(nama=mapel, defaults={'dibuat_oleh': request.user})
            ruang = RuangKerja.objects.create(
                mapel=mapel, kelas=kelas_obj.nama, kelas_baru=kelas_obj,
                deskripsi=request.POST.get('deskripsi', ''),
                guru=request.user
            )
            messages.success(request, 'Mata pelajaran berhasil ditambahkan. Sekarang tambahkan anggota siswanya.')
            return redirect('ruang_kerja:kelola_anggota', ruang_id=ruang.id)
    return render(request, 'ruang_kerja/tambah_mapel_kelas.html', {'kelas_obj': kelas_obj, 'mapel_list': mapel_list})


# ============================================================
# RAPOR DIGITAL (nilai otomatis dari rata-rata tugas + narasi guru)
# ============================================================

def hitung_rata_rata_nilai(ruang, siswa):
    avg = SubmisiTugas.objects.filter(
        tugas__ruang_kerja=ruang, siswa=siswa, nilai__isnull=False
    ).aggregate(a=Avg('nilai'))['a']
    return round(avg, 1) if avg is not None else None


def _draft_akademik(ruang, siswa, rata2):
    nama_depan = siswa.nama.split()[0] if siswa.nama else siswa.nama
    mastery_values = []
    jumlah_mastered = 0
    total_topik = 0
    for topik in ruang.materi.all():
        m = topik.hitung_mastery(siswa)
        if m is not None:
            mastery_values.append(m)
            total_topik += 1
            if topik.is_mastered(siswa):
                jumlah_mastered += 1
    rata2_mastery = round(sum(mastery_values) / len(mastery_values), 1) if mastery_values else None

    if total_topik == 0:
        return f'Penilaian topik untuk {nama_depan} belum tersedia pada periode ini.'

    jumlah_belum = total_topik - jumlah_mastered

    if jumlah_mastered > 0:
        kalimat = f'{nama_depan} mampu menuntaskan {jumlah_mastered} dari {total_topik} topik pembelajaran yang diberikan.'
    else:
        kalimat = f'{nama_depan} telah mengikuti proses pembelajaran pada {total_topik} topik yang diberikan.'

    if rata2:
        kalimat += f' Hal ini didukung dengan rata-rata nilai tugas pada angka {rata2}.'

    if jumlah_belum > 0:
        kalimat += f' Di samping itu, {nama_depan} perlu meningkatkan pemahaman pada {jumlah_belum} topik yang belum dikuasai secara tuntas.'

    if jumlah_belum == 0:
        kalimat += f' Harapannya, {nama_depan} terus mempertahankan semangat belajar dan siap menghadapi topik pembelajaran berikutnya.'
    else:
        kalimat += f' Harapannya, {nama_depan} terus berkomitmen memperkuat pemahaman melalui latihan dan pendampingan yang konsisten.'

    return kalimat

def generate_draft_komentar(ruang, siswa, rata2):
    """Draf narasi rapor: akademik (mastery topik) + Tugas Kreasi (skor rubrik) + Misi Dunia Nyata."""
    from kreasi.narasi import susun_narasi_kreasi
    from misi.ringkasan import narasi_misi
    akademik = _draft_akademik(ruang, siswa, rata2)
    kreasi = susun_narasi_kreasi(ruang, siswa)
    misi = narasi_misi(siswa, ruang)
    if not (kreasi or misi):
        return akademik
    ada_topik = any(t.hitung_mastery(siswa) is not None for t in ruang.materi.all())
    bagian = [akademik] if ada_topik else []   # kelas tanpa nilai topik: akademik dilewati
    if kreasi:
        bagian.append(kreasi)
    if misi:
        bagian.append(misi)
    return '\n\n'.join(bagian)


def generate_draft_fisik_motorik(ruang, siswa):
    """Draf kolom Fisik & Motorik dari skor rubrik Tugas Kreasi (dimensi Motorik Halus). '' bila belum ada."""
    from kreasi.narasi import susun_narasi_bidang
    return susun_narasi_bidang(ruang, siswa)['fisik_motorik']


@login_required
def rapor_ruang_kerja(request, ruang_id):
    ruang = get_object_or_404(RuangKerja, id=ruang_id)
    if _bukan_staf(request.user):
        messages.error(request, 'Hanya guru yang dapat melihat halaman rapor kelas.')
        return redirect('ruang_kerja:detail', ruang_id=ruang.id)

    anggota_list = AnggotaRuangKerja.objects.filter(ruang_kerja=ruang).select_related('siswa').order_by('siswa__nama')
    catatan_map = {
        c.siswa_id: c
        for c in CatatanRapor.objects.filter(ruang_kerja=ruang)
    }

    data = []
    for a in anggota_list:
        rata2 = hitung_rata_rata_nilai(ruang, a.siswa)
        catatan_obj = catatan_map.get(a.siswa_id)
        catatan_ada = catatan_obj.catatan if catatan_obj else ''
        catatan_fisik_ada = catatan_obj.catatan_fisik_motorik if catatan_obj else ''
        draft_fisik = '' if catatan_fisik_ada else generate_draft_fisik_motorik(ruang, a.siswa)
        data.append({
            'siswa': a.siswa,
            'rata2': rata2,
            'catatan': catatan_ada,
            'catatan_disiplin': catatan_obj.catatan_disiplin if catatan_obj else '',
            'catatan_fisik_motorik': catatan_fisik_ada or draft_fisik,
            'draft_fisik': bool(draft_fisik),
            'draft_komentar': catatan_ada or generate_draft_komentar(ruang, a.siswa, rata2),
        })

    return render(request, 'ruang_kerja/rapor_ruang_kerja.html', {
        'ruang': ruang,
        'data': data,
    })


@login_required
def simpan_catatan_rapor(request, ruang_id, siswa_id):
    ruang = get_object_or_404(RuangKerja, id=ruang_id)
    siswa = get_object_or_404(Siswa, id=siswa_id)
    if _bukan_staf(request.user):
        messages.error(request, 'Hanya guru yang dapat mengisi catatan rapor.')
        return redirect('ruang_kerja:detail', ruang_id=ruang.id)
    if request.method == 'POST':
        catatan_text = request.POST.get('catatan', '').strip()
        catatan_disiplin_text = request.POST.get('catatan_disiplin', '').strip()
        catatan_fisik_text = request.POST.get('catatan_fisik_motorik', '').strip()
        CatatanRapor.objects.update_or_create(
            ruang_kerja=ruang, siswa=siswa,
            defaults={
                'catatan': catatan_text,
                'catatan_disiplin': catatan_disiplin_text,
                'catatan_fisik_motorik': catatan_fisik_text,
                'diperbarui_oleh': request.user,
            }
        )
        messages.success(request, f'Catatan rapor {siswa.nama} disimpan.')
    return redirect('ruang_kerja:rapor_ruang_kerja', ruang_id=ruang.id)


@login_required
def rapor_siswa(request, ruang_id, siswa_id):
    ruang = get_object_or_404(RuangKerja, id=ruang_id)
    siswa = get_object_or_404(Siswa, id=siswa_id)

    if request.user.role == 'siswa':
        siswa_obj = get_siswa_obj(request.user)
        if not siswa_obj or siswa_obj.id != siswa.id or not is_anggota(ruang, siswa_obj):
            messages.error(request, 'Anda tidak memiliki akses ke rapor ini.')
            return redirect('ruang_kerja:daftar')

    tugas_nilai = SubmisiTugas.objects.filter(
        tugas__ruang_kerja=ruang, siswa=siswa
    ).select_related('tugas').order_by('tugas__dibuat_pada')

    catatan_obj = CatatanRapor.objects.filter(ruang_kerja=ruang, siswa=siswa).first()

    penilaian_topik_list = []
    for topik in ruang.materi.all():
        penilaian_qs = PenilaianTopik.objects.filter(materi=topik, siswa=siswa).order_by('dibuat_pada')
        formatif_list = [p for p in penilaian_qs if p.jenis == 'formatif']
        sumatif = next((p for p in penilaian_qs if p.jenis == 'sumatif'), None)
        remedial = next((p for p in penilaian_qs if p.jenis == 'remedial'), None)
        nilai_formatif = [f.nilai for f in formatif_list if f.nilai is not None]
        rata2_formatif = round(sum(nilai_formatif) / len(nilai_formatif), 1) if nilai_formatif else None
        mastery = topik.hitung_mastery(siswa)
        is_mastered = topik.is_mastered(siswa)

        if formatif_list or sumatif or remedial:
            penilaian_topik_list.append({
                'topik': topik,
                'formatif_list': formatif_list,
                'rata2_formatif': rata2_formatif,
                'sumatif': sumatif,
                'remedial': remedial,
                'mastery': mastery,
                'is_mastered': is_mastered,
            })

    mastery_values = [item['mastery'] for item in penilaian_topik_list if item['mastery'] is not None]
    rata2_mastery = round(sum(mastery_values) / len(mastery_values), 1) if mastery_values else None
    jumlah_topik_mastered = sum(1 for item in penilaian_topik_list if item['is_mastered'])

    from misi.ringkasan import ringkasan_rapor
    return render(request, 'ruang_kerja/rapor_siswa.html', {
        'ruang': ruang,
        'siswa': siswa,
        'tugas_nilai': tugas_nilai,
        'rata2': hitung_rata_rata_nilai(ruang, siswa),
        'catatan': catatan_obj.catatan if catatan_obj else '',
        'catatan_disiplin': catatan_obj.catatan_disiplin if catatan_obj else '',
        'catatan_fisik_motorik': catatan_obj.catatan_fisik_motorik if catatan_obj else '',
        'penilaian_topik_list': penilaian_topik_list,
        'rata2_mastery': rata2_mastery,
        'jumlah_topik_mastered': jumlah_topik_mastered,
        'total_topik_dinilai': len(penilaian_topik_list),
        'misi_rapor': ringkasan_rapor(siswa, ruang),
    })


@login_required
def kelola_soal(request, tugas_id):
    tugas = get_object_or_404(Tugas, id=tugas_id)
    if _bukan_staf(request.user):
        return redirect('ruang_kerja:detail', ruang_id=tugas.ruang_kerja.id)
    soal_list = tugas.soal_pg.prefetch_related('opsi').all()
    return render(request, 'ruang_kerja/kelola_soal.html', {
        'tugas': tugas, 'soal_list': soal_list,
    })


@login_required
def tambah_soal(request, tugas_id):
    tugas = get_object_or_404(Tugas, id=tugas_id)
    if _bukan_staf(request.user):
        return redirect('ruang_kerja:detail', ruang_id=tugas.ruang_kerja.id)
    if request.method == 'POST':
        urutan = tugas.soal_pg.count()
        soal = SoalPG.objects.create(
            tugas=tugas,
            pertanyaan=request.POST.get('pertanyaan'),
            urutan=urutan,
        )
        opsi_teks = request.POST.getlist('opsi_teks')
        jawaban_benar = request.POST.get('jawaban_benar')
        for i, teks in enumerate(opsi_teks):
            if teks.strip():
                OpsiPG.objects.create(
                    soal=soal,
                    teks=teks,
                    is_benar=(str(i) == jawaban_benar),
                )
        messages.success(request, 'Soal berhasil ditambahkan.')
    return redirect('ruang_kerja:kelola_soal', tugas_id=tugas.id)


@login_required
def hapus_soal(request, soal_id):
    soal = get_object_or_404(SoalPG, id=soal_id)
    tugas_id = soal.tugas.id
    if not _bukan_staf(request.user) and request.method == 'POST':
        soal.delete()
        messages.success(request, 'Soal berhasil dihapus.')
    return redirect('ruang_kerja:kelola_soal', tugas_id=tugas_id)


@login_required
def izinkan_ulang(request, submisi_id):
    submisi = get_object_or_404(SubmisiTugas, id=submisi_id)
    tugas = submisi.tugas
    if _bukan_staf(request.user):
        messages.error(request, 'Hanya guru yang dapat mengizinkan pengerjaan ulang.')
        return redirect('ruang_kerja:detail', ruang_id=tugas.ruang_kerja.id)
    if request.method == 'POST':
        submisi.boleh_ulang = True
        submisi.save(update_fields=['boleh_ulang'])
        messages.success(request, f'{submisi.siswa.nama} sekarang boleh mengerjakan ulang "{tugas.judul}".')
    return redirect('ruang_kerja:detail_tugas', tugas_id=tugas.id)
