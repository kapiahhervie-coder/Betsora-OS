import os
import uuid

from django.db import models
from django.utils import timezone
from accounts.tenancy import SekolahManager
from django.db.models import Q
from accounts.models import User
from kreasi.storage import private_storage


def _path_lampiran(instance, filename):
    ext = os.path.splitext(filename)[1].lower()[:10]
    return f'chat/{uuid.uuid4().hex}{ext}'


class Percakapan(models.Model):
    objects = SekolahManager('peserta_1__sekolah', 'peserta_2__sekolah')

    peserta_1 = models.ForeignKey(User, on_delete=models.CASCADE, related_name='percakapan_sebagai_1')
    peserta_2 = models.ForeignKey(User, on_delete=models.CASCADE, related_name='percakapan_sebagai_2')
    bersih_1 = models.DateTimeField(null=True, blank=True)   # riwayat peserta_1 dihapus sampai waktu ini
    bersih_2 = models.DateTimeField(null=True, blank=True)
    dibuat_pada = models.DateTimeField(auto_now_add=True)
    diperbarui_pada = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-diperbarui_pada']
        unique_together = ('peserta_1', 'peserta_2')

    def __str__(self):
        return f'{self.peserta_1} & {self.peserta_2}'

    def lawan_bicara(self, user):
        return self.peserta_2 if self.peserta_1 == user else self.peserta_1

    def pesan_terakhir(self):
        return self.pesan.last()

    def batas_bersih(self, user):
        return self.bersih_1 if self.peserta_1_id == user.id else self.bersih_2

    def pesan_terlihat(self, user):
        """Pesan yang masih terlihat oleh `user` (riwayat yang ia hapus disembunyikan hanya darinya)."""
        batas = self.batas_bersih(user)
        qs = self.pesan.all()
        return qs.filter(dikirim_pada__gt=batas) if batas else qs

    @staticmethod
    def get_or_create_antara(user_a, user_b):
        percakapan = Percakapan.objects.filter(
            Q(peserta_1=user_a, peserta_2=user_b) | Q(peserta_1=user_b, peserta_2=user_a)
        ).first()
        if percakapan:
            return percakapan
        return Percakapan.objects.create(peserta_1=user_a, peserta_2=user_b)


class PesanPribadi(models.Model):
    objects = SekolahManager('percakapan__peserta_1__sekolah')

    percakapan = models.ForeignKey(Percakapan, on_delete=models.CASCADE, related_name='pesan')
    pengirim = models.ForeignKey(User, on_delete=models.CASCADE, related_name='pesan_terkirim')
    isi = models.TextField(blank=True)
    dikirim_pada = models.DateTimeField(auto_now_add=True)
    sudah_dibaca = models.BooleanField(default=False)
    lampiran = models.FileField(upload_to=_path_lampiran, storage=private_storage, blank=True, null=True)
    nama_lampiran = models.CharField(max_length=150, blank=True)
    dihapus = models.BooleanField(default=False)
    dihapus_pada = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['dikirim_pada']

    def __str__(self):
        return f'{self.pengirim}: {self.isi[:30]}'


class Grup(models.Model):
    """Grup chat. Bila `ruang_kerja` terisi, grup dibuat otomatis untuk guru dan siswa ruang kerja itu."""
    objects = SekolahManager()

    sekolah = models.ForeignKey('accounts.Sekolah', on_delete=models.PROTECT, null=True, blank=True)
    nama = models.CharField(max_length=80)
    ruang_kerja = models.OneToOneField('ruang_kerja.RuangKerja', on_delete=models.CASCADE, null=True, blank=True,
                                       related_name='grup_chat')
    dibuat_oleh = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='grup_dibuat')
    dibuat_pada = models.DateTimeField(auto_now_add=True)
    diperbarui_pada = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-diperbarui_pada']

    def __str__(self):
        return self.nama

    @property
    def otomatis(self):
        return self.ruang_kerja_id is not None


class AnggotaGrup(models.Model):
    objects = SekolahManager('grup__sekolah')

    grup = models.ForeignKey(Grup, on_delete=models.CASCADE, related_name='anggota')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='keanggotaan_grup')
    admin = models.BooleanField(default=False)
    terakhir_dibaca = models.DateTimeField(default=timezone.now)
    bersih_pada = models.DateTimeField(null=True, blank=True)   # riwayat grup dihapus (hanya untuk anggota ini)
    bergabung_pada = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('grup', 'user')
        ordering = ['-admin', 'bergabung_pada', 'id']

    def __str__(self):
        return f'{self.user} di {self.grup}'


class PesanGrup(models.Model):
    objects = SekolahManager('grup__sekolah')

    grup = models.ForeignKey(Grup, on_delete=models.CASCADE, related_name='pesan')
    pengirim = models.ForeignKey(User, on_delete=models.CASCADE, related_name='pesan_grup_terkirim')
    isi = models.TextField(blank=True)
    lampiran = models.FileField(upload_to=_path_lampiran, storage=private_storage, blank=True, null=True)
    nama_lampiran = models.CharField(max_length=150, blank=True)
    dikirim_pada = models.DateTimeField(auto_now_add=True)
    dihapus = models.BooleanField(default=False)
    dihapus_pada = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['dikirim_pada', 'id']

    def __str__(self):
        return f'{self.pengirim}: {self.isi[:30]}'
