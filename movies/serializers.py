def movie_data(movie):
    return {
        "id": str(movie.id), "title": movie.title, "synopsis": movie.synopsis,
        "poster_url": movie.poster_url, "trailer_url": movie.trailer_url,
        "rating": float(movie.rating), "release_date": movie.release_date.isoformat() if movie.release_date else None,
        "duration_minutes": movie.duration_minutes, "genres": [x.name for x in movie.genres.all()],
        "languages": [x.name for x in movie.languages.all()], "featured": movie.featured,
    }
