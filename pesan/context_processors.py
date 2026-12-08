from .layanan import tandai_aktif, total_belum


def chat_belum_dibaca(request):
    """Jumlah pesan chat (pribadi + grup) yang belum dibaca, untuk lencana di sidebar."""
    user = getattr(request, 'user', None)
    if not user or not user.is_authenticated:
        return {}
    tandai_aktif(user)   # membuka halaman apa pun berarti pesan yang masuk sudah diterima
    return {'chat_belum_dibaca': total_belum(user)}
