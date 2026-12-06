from .layanan import total_belum


def chat_belum_dibaca(request):
    """Jumlah pesan chat (pribadi + grup) yang belum dibaca, untuk lencana di sidebar."""
    user = getattr(request, 'user', None)
    if not user or not user.is_authenticated:
        return {}
    return {'chat_belum_dibaca': total_belum(user)}
