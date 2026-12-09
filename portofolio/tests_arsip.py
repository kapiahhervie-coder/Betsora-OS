"""Tes arsip portofolio akhir tahun (ZIP berisi index.html dan media)."""
import io
import zipfile

from django.core.files.base import ContentFile
from django.urls import reverse

from .models import KaryaSiswa
from .tests import DasarPortofolio, PNG_KECIL, TANPA_BATASAN_ORTU

MP4_PALSU = b"\x00\x00\x00\x18ftypmp42" + b"VIDEO-UTUH" * 50


def buka_zip(resp):
    return zipfile.ZipFile(io.BytesIO(b"".join(resp.streaming_content)))


class ArsipTests(DasarPortofolio):
    def setUp(self):
        self.foto = KaryaSiswa(siswa=self.a, judul="Foto Pameran", dibagikan=True, deskripsi="Deskripsi-FOTO", refleksi="Refleksi-FOTO")
        self.foto.file.save("pameran.png", ContentFile(PNG_KECIL), save=True)
        self.video = KaryaSiswa(siswa=self.a, judul="Video Drama", dibagikan=True)
        self.video.file.save("drama.mp4", ContentFile(MP4_PALSU), save=True)
        self.privat = KaryaSiswa(siswa=self.a, judul="Rahasia Pribadi", dibagikan=False)
        self.privat.file.save("rahasia.png", ContentFile(PNG_KECIL), save=True)
        self.yt = KaryaSiswa.objects.create(
            siswa=self.a, judul="Video Youtube", dibagikan=True, video_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ")

    def url(self, siswa=None):
        return reverse("portofolio:arsip", args=[(siswa or self.a).id])

    def unduh(self, user, siswa=None):
        self.client.force_login(user)
        return self.client.get(self.url(siswa))

    def test_anonim_dialihkan(self):
        self.assertEqual(self.client.get(self.url()).status_code, 302)

    def test_hanya_akses_penuh(self):
        self.assertEqual(self.unduh(self.user_b).status_code, 403)   # siswa lain
        self.assertIn(self.unduh(self.ortu_b).status_code, (302, 403))   # orang tua anak lain: dialihkan/ditolak
        for user in (self.user_a, self.guru, self.ortu_a):
            self.assertEqual(self.unduh(user).status_code, 200, msg=user.username)

    def test_post_ditolak(self):
        self.client.force_login(self.user_a)
        self.assertEqual(self.client.post(self.url()).status_code, 405)

    def test_isi_zip_utuh_media_dan_teks(self):
        resp = self.unduh(self.user_a)
        self.assertEqual(resp["Content-Type"], "application/zip")
        self.assertIn("attachment", resp["Content-Disposition"])
        self.assertIn("Portofolio-anak-a-", resp["Content-Disposition"])
        z = buka_zip(resp)
        nama = z.namelist()
        self.assertIn("index.html", nama)
        self.assertIn("BACA-SAYA.txt", nama)
        media = [n for n in nama if n.startswith("media/")]
        isi = {n: z.read(n) for n in media}
        self.assertTrue(any(v == PNG_KECIL for v in isi.values()))
        self.assertTrue(any(v == MP4_PALSU for v in isi.values()))       # video utuh, byte demi byte
        html = z.read("index.html").decode()
        for teks in ("Anak A", "Foto Pameran", "Deskripsi-FOTO", "Refleksi-FOTO", "Video Drama", "TOPIK-RAHASIA-A"):
            self.assertIn(teks, html)
        self.assertIn("<video controls", html)
        self.assertIn('<img src="media/', html)
        # Setiap media yang dirujuk memang ada di ZIP.
        for n in media:
            self.assertIn(n, html)

    def test_video_youtube_hanya_tautan(self):
        html = buka_zip(self.unduh(self.user_a)).read("index.html").decode()
        self.assertIn("https://www.youtube.com/watch?v=dQw4w9WgXcQ", html)
        self.assertIn("Butuh internet", html)
        self.assertNotIn("<iframe", html)

    def test_mandiri_tanpa_sumber_luar(self):
        html = buka_zip(self.unduh(self.user_a)).read("index.html").decode()
        self.assertNotIn("<script", html)
        self.assertNotIn("cdn.", html)
        self.assertNotIn("fonts.googleapis", html)
        self.assertNotIn("csrf", html.lower())
        self.assertNotIn("/portofolio/", html)       # tak ada alamat situs yang butuh login

    def test_staf_dan_pemilik_ikut_membawa_karya_privat(self):
        for user in (self.user_a, self.guru):
            html = buka_zip(self.unduh(user)).read("index.html").decode()
            self.assertIn("Rahasia Pribadi", html, msg=user.username)

    @TANPA_BATASAN_ORTU
    def test_orang_tua_tidak_mendapat_karya_privat(self):
        z = buka_zip(self.unduh(self.ortu_a))
        html = z.read("index.html").decode()
        self.assertIn("Foto Pameran", html)
        self.assertNotIn("Rahasia Pribadi", html)
        self.assertEqual(len([n for n in z.namelist() if n.startswith("media/")]), 2)   # foto + video, tanpa privat

    def test_berkas_hilang_tidak_menggagalkan_arsip(self):
        self.foto.file.storage.delete(self.foto.file.name)
        z = buka_zip(self.unduh(self.user_a))
        html = z.read("index.html").decode()
        self.assertIn("tidak ditemukan", html)
        self.assertIn("Video Drama", html)

    def test_nama_berbahaya_tidak_keluar_folder(self):
        self.foto.judul = "../../etc/passwd"
        self.foto.save()
        for n in buka_zip(self.unduh(self.user_a)).namelist():
            self.assertFalse(n.startswith("/") or ".." in n, msg=n)

    def test_tema_mengikuti_jenjang(self):
        html = buka_zip(self.unduh(self.user_a)).read("index.html").decode()
        self.assertIn('class="pf-root pf-sd"', html)    # kelas 3A = SD

    def test_tombol_unduh_di_halaman_detail(self):
        self.client.force_login(self.user_a)
        self.assertContains(self.client.get(reverse("portofolio:detail", args=[self.a.id])), self.url())
        self.client.force_login(self.user_b)
        resp = self.client.get(reverse("portofolio:detail", args=[self.a.id]))
        self.assertNotContains(resp, self.url())


class ArsipKelasTests(DasarPortofolio):
    def test_hanya_staf(self):
        url = reverse("portofolio:arsip_kelas")
        for user in (self.user_a, self.ortu_a):
            self.client.force_login(user)
            self.assertNotEqual(self.client.get(url).status_code, 200, msg=user.username)

    def test_zip_kelas_berisi_folder_tiap_siswa(self):
        self.client.force_login(self.guru)
        resp = self.client.get(reverse("portofolio:arsip_kelas"), {"kelas": "3A"})
        self.assertEqual(resp.status_code, 200)
        nama = buka_zip(resp).namelist()
        self.assertIn(f"anak-a-{self.a.id}/index.html", nama)
        self.assertIn(f"anak-b-{self.b.id}/index.html", nama)

    def test_kelas_kosong_404(self):
        self.client.force_login(self.guru)
        self.assertEqual(self.client.get(reverse("portofolio:arsip_kelas"), {"kelas": "9Z"}).status_code, 404)
