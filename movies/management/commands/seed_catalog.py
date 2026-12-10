from datetime import timedelta
from django.core.management.base import BaseCommand
from django.utils import timezone
from movies.models import Genre, Language, Movie, Show, Theater

DEMO = [
    ("The Last Light", "A story about the people who never leave.", 8.6, ["Drama","Thriller"], ["English"]),
    ("Blue Hour", "A small seaside town. One unforgettable summer.", 8.1, ["Romance","Drama"], ["Hindi","English"]),
    ("The Other Side", "A gripping mystery that stays with you.", 7.9, ["Thriller","Mystery"], ["Telugu"]),
    ("Moonflower", "When the world slows down, something magical wakes up.", 8.4, ["Fantasy","Adventure"], ["English","Tamil"]),
    ("Weekend Plans", "Two families and a weekend no one forgets.", 7.5, ["Comedy"], ["Hindi"]),
    ("Wild Current", "The ocean keeps its own secrets.", 9.0, ["Documentary"], ["English"]),
    ("After the Rain", "Two people find their own quiet.", 8.2, ["Romance","Drama"], ["Kannada","English"]),
    ("The Long Game", "Champions are made in the moments no one sees.", 8.7, ["Sports","Drama"], ["Hindi","Telugu"]),
    ("Parallel", "One choice. Two timelines. An entirely different life.", 8.0, ["Sci-Fi","Thriller"], ["English","Hindi"]),
    ("Little Things", "A family finds its way back to what matters.", 7.8, ["Family","Comedy"], ["Tamil"]),
    ("Raja Saab", "A larger-than-life adventure with a heart of gold.", 8.3, ["Action","Adventure"], ["Telugu","Hindi"]),
    ("A Quiet Place", "The bravest thing you can do is listen.", 7.7, ["Horror","Mystery"], ["English"]),
]
POSTERS=["https://image.tmdb.org/t/p/w500/8Gxv8gSFCU0XGDykEGv7zR1n2ua.jpg","https://image.tmdb.org/t/p/w500/9ZlGiEKmcYrrxmiEdz3v8bSfuAW.jpg","https://image.tmdb.org/t/p/w500/4cR3hImKd78dSs652PAkSAyJ5Cx.jpg","https://image.tmdb.org/t/p/w500/1pdfLvkbY9ohJlCjQH2CZjjYVvJ.jpg","https://image.tmdb.org/t/p/w500/bVZRMlpjTAO2pJK6v90buFgVbSW.jpg","https://image.tmdb.org/t/p/w500/8b8R8l88Qje9dn9OE8PY05Nxl1X.jpg","https://image.tmdb.org/t/p/w500/7ZKksd5Q0i4xIGM0G7ih1Hqg0Po.jpg","https://image.tmdb.org/t/p/w500/7WsyChQLEftFiDOVTGkv3hFpyyt.jpg","https://image.tmdb.org/t/p/w500/5a4JdoFwll5DRtKMe7JLuGQ9yJm.jpg","https://image.tmdb.org/t/p/w500/2VUmvqsHb6cEtdfscEA6fqqVzLg.jpg","https://image.tmdb.org/t/p/w500/6izwz7rsy95ARzTR3poZ8H6c5pp.jpg","https://image.tmdb.org/t/p/w500/2hFvxCCWrTmCYwfy7yum0GKRi3Y.jpg"]

class Command(BaseCommand):
    help = "Create the demo films, theaters, shows, and optionally 5,000 catalog rows."
    def add_arguments(self, parser): parser.add_argument("--scale", action="store_true", help="Also generate 5,000 catalog rows.")
    def handle(self, *args, **opts):
        genres={x.name:x for x in Genre.objects.all()}; languages={x.name:x for x in Language.objects.all()}
        for name in sorted({g for row in DEMO for g in row[3]} | {"Action","Adventure","Comedy","Drama","Family","Fantasy","Horror","Mystery","Romance","Sci-Fi","Sports","Thriller"}):
            if name not in genres: genres[name]=Genre.objects.create(name=name)
        for name in ["English","Hindi","Kannada","Malayalam","Tamil","Telugu"]:
            if name not in languages: languages[name]=Language.objects.create(name=name)
        movies=[]
        for i,(title,synopsis,rating,movie_genres,movie_languages) in enumerate(DEMO):
            movie,_=Movie.objects.get_or_create(title=title,defaults={"synopsis":synopsis,"poster_url":POSTERS[i],"rating":rating,"release_date":timezone.localdate()-timedelta(days=i*4),"duration_minutes":97+i*4,"featured":i in (0,3)})
            movie.genres.set([genres[x] for x in movie_genres]); movie.languages.set([languages[x] for x in movie_languages]); movies.append(movie)
        theaters=[]
        for name,address in [("PVR Cinemas · Orion Mall","Rajajinagar, Bengaluru"),("INOX · Garuda Mall","Magrath Road, Bengaluru"),("Cinepolis · Nexus Shantiniketan","Whitefield, Bengaluru")]:
            theater,_=Theater.objects.get_or_create(name=name,defaults={"address":address}); theaters.append(theater)
        for i,movie in enumerate(movies[:6]):
            if not Show.objects.filter(movie=movie,theater=theaters[i%3],starts_at__date=timezone.localdate()).exists():
                Show.objects.create(movie=movie,theater=theaters[i%3],starts_at=timezone.now()+timedelta(hours=3+i),seat_count=80,seat_price_cents=24000)
        if opts["scale"]:
            existing=set(Movie.objects.filter(title__startswith="Catalog Film ").values_list("title",flat=True))
            batch=[]
            for i in range(1,5001):
                title=f"Catalog Film {i}"
                if title not in existing: batch.append(Movie(title=title,synopsis=f"A representative catalog synopsis for film {i}.",poster_url=f"https://placehold.co/500x750/222128/F6EEE8?text=Film+{i}",rating=5+(i%50)/10,release_date=timezone.localdate()-timedelta(days=i%365),duration_minutes=80+i%90))
            Movie.objects.bulk_create(batch,batch_size=500)
            catalog=list(Movie.objects.filter(title__startswith="Catalog Film ").only("id","title"))
            genre_through=Movie.genres.through; language_through=Movie.languages.through
            genre_rows=[]; language_rows=[]; sorted_genres=sorted(genres); sorted_languages=sorted(languages)
            for movie in catalog:
                number=int(movie.title.rsplit(" ",1)[1])
                genre_rows.append(genre_through(movie_id=movie.id,genre_id=genres[sorted_genres[number%len(sorted_genres)]].id))
                language_rows.append(language_through(movie_id=movie.id,language_id=languages[sorted_languages[number%len(sorted_languages)]].id))
            genre_through.objects.bulk_create(genre_rows,batch_size=500,ignore_conflicts=True)
            language_through.objects.bulk_create(language_rows,batch_size=500,ignore_conflicts=True)
            existing_show_movies=set(Show.objects.filter(movie__title__startswith="Catalog Film ").values_list("movie_id",flat=True))
            show_start=timezone.now().replace(minute=0,second=0,microsecond=0)
            catalog_shows=[]
            for movie in catalog:
                if movie.id in existing_show_movies: continue
                number=int(movie.title.rsplit(" ",1)[1])
                for slot in range(3):
                    catalog_shows.append(Show(
                        movie_id=movie.id,
                        theater=theaters[(number+slot)%len(theaters)],
                        starts_at=show_start+timedelta(days=1+(number+slot*4)%14,hours=12+(number+slot*3)%10),
                        seat_count=80,
                        seat_price_cents=24000,
                    ))
            Show.objects.bulk_create(catalog_shows,batch_size=500)
        self.stdout.write(self.style.SUCCESS(f"Catalog ready ({Movie.objects.count()} movies)."))
