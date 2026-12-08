from django.urls import path
from . import views

app_name = 'pesan'

urlpatterns = [
    path('', views.daftar_percakapan, name='daftar'),
    path('kontak/', views.pilih_kontak, name='pilih_kontak'),
    path('chat/<int:user_id>/', views.buka_chat, name='chat'),
    path('chat/<int:user_id>/baru/', views.chat_baru, name='chat_baru'),
    path('ringkas/', views.daftar_json, name='daftar_json'),
    path('grup/baru/', views.grup_baru, name='grup_baru'),
    path('grup/<int:grup_id>/', views.grup_chat, name='grup'),
    path('grup/<int:grup_id>/baru/', views.grup_baru_pesan, name='grup_baru_pesan'),
    path('grup/<int:grup_id>/info/', views.grup_info, name='grup_info'),
    path('lampiran/<str:jenis>/<int:pesan_id>/', views.lampiran, name='lampiran'),
    path('hapus/<str:jenis>/<int:pesan_id>/', views.hapus_pesan, name='hapus_pesan'),
    path('bersihkan/<str:jenis>/<int:objek_id>/', views.bersihkan, name='bersihkan'),
]
