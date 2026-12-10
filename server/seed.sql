INSERT INTO movies(id,title,synopsis,poster_url,trailer_url,rating,release_date,duration_minutes,genres,languages,featured) VALUES
('00000000-0000-4000-8000-000000000001','The Last Light','Somewhere between the city that never sleeps and the people who never leave, one more story begins.','https://image.tmdb.org/t/p/w500/8Gxv8gSFCU0XGDykEGv7zR1n2ua.jpg','https://www.youtube.com/watch?v=dQw4w9WgXcQ',8.6,'2026-10-10',131,ARRAY['Drama','Thriller'],ARRAY['English'],true),
('00000000-0000-4000-8000-000000000002','Blue Hour','A small seaside town. A missing song. One unforgettable summer.','https://image.tmdb.org/t/p/w500/9ZlGiEKmcYrrxmiEdz3v8bSfuAW.jpg',NULL,8.1,'2026-10-08',116,ARRAY['Romance','Drama'],ARRAY['Hindi','English'],false),
('00000000-0000-4000-8000-000000000003','The Other Side','The truth is closer than you think. A gripping mystery that stays with you.','https://image.tmdb.org/t/p/w500/4cR3hImKd78dSs652PAkSAyJ5Cx.jpg',NULL,7.9,'2026-10-03',142,ARRAY['Thriller','Mystery'],ARRAY['Telugu'],false),
('00000000-0000-4000-8000-000000000004','Moonflower','When the world slows down, something magical wakes up.','https://image.tmdb.org/t/p/w500/1pdfLvkbY9ohJlCjQH2CZjjYVvJ.jpg',NULL,8.4,'2026-09-26',124,ARRAY['Fantasy','Adventure'],ARRAY['English','Tamil'],true),
('00000000-0000-4000-8000-000000000005','Weekend Plans','Two families, one very wrong invitation, and a weekend no one forgets.','https://image.tmdb.org/t/p/w500/bVZRMlpjTAO2pJK6v90buFgVbSW.jpg',NULL,7.5,'2026-09-18',109,ARRAY['Comedy'],ARRAY['Hindi'],false),
('00000000-0000-4000-8000-000000000006','Wild Current','The ocean keeps its own secrets. A nature documentary from the edge of the world.','https://image.tmdb.org/t/p/w500/8b8R8l88Qje9dn9OE8PY05Nxl1X.jpg',NULL,9.0,'2026-09-12',97,ARRAY['Documentary'],ARRAY['English'],false),
('00000000-0000-4000-8000-000000000007','After the Rain','In a city full of noise, two people find their own quiet.','https://image.tmdb.org/t/p/w500/7ZKksd5Q0i4xIGM0G7ih1Hqg0Po.jpg',NULL,8.2,'2026-09-06',128,ARRAY['Romance','Drama'],ARRAY['Kannada','English'],false),
('00000000-0000-4000-8000-000000000008','The Long Game','Champions are made in the moments no one sees.','https://image.tmdb.org/t/p/w500/7WsyChQLEftFiDOVTGkv3hFpyyt.jpg',NULL,8.7,'2026-08-29',138,ARRAY['Sports','Drama'],ARRAY['Hindi','Telugu'],false),
('00000000-0000-4000-8000-000000000009','Parallel','One choice. Two timelines. An entirely different life.','https://image.tmdb.org/t/p/w500/5a4JdoFwll5DRtKMe7JLuGQ9yJm.jpg',NULL,8.0,'2026-08-22',133,ARRAY['Sci-Fi','Thriller'],ARRAY['English','Hindi'],false),
('00000000-0000-4000-8000-000000000010','Little Things','A family finds its way back to what matters.','https://image.tmdb.org/t/p/w500/2VUmvqsHb6cEtdfscEA6fqqVzLg.jpg',NULL,7.8,'2026-08-14',112,ARRAY['Family','Comedy'],ARRAY['Tamil'],false),
('00000000-0000-4000-8000-000000000011','Raja Saab','A larger-than-life adventure with a heart of gold.','https://image.tmdb.org/t/p/w500/6izwz7rsy95ARzTR3poZ8H6c5pp.jpg',NULL,8.3,'2026-08-09',151,ARRAY['Action','Adventure'],ARRAY['Telugu','Hindi'],false),
('00000000-0000-4000-8000-000000000012','A Quiet Place','The bravest thing you can do is listen.','https://image.tmdb.org/t/p/w500/2hFvxCCWrTmCYwfy7yum0GKRi3Y.jpg',NULL,7.7,'2026-07-30',105,ARRAY['Horror','Mystery'],ARRAY['English'],false)
ON CONFLICT(id) DO NOTHING;
INSERT INTO theaters(id,name,address) VALUES
('10000000-0000-4000-8000-000000000001','PVR Cinemas · Orion Mall','Rajajinagar, Bengaluru'),
('10000000-0000-4000-8000-000000000002','INOX · Garuda Mall','Magrath Road, Bengaluru'),
('10000000-0000-4000-8000-000000000003','Cinepolis · Nexus Shantiniketan','Whitefield, Bengaluru') ON CONFLICT(id) DO NOTHING;
INSERT INTO shows(id,movie_id,theater_id,starts_at,seat_count,seat_price_cents) VALUES
('20000000-0000-4000-8000-000000000001','00000000-0000-4000-8000-000000000001','10000000-0000-4000-8000-000000000001',now()+interval '3 hours',80,24000),
('20000000-0000-4000-8000-000000000002','00000000-0000-4000-8000-000000000001','10000000-0000-4000-8000-000000000002',now()+interval '6 hours',80,22000),
('20000000-0000-4000-8000-000000000003','00000000-0000-4000-8000-000000000002','10000000-0000-4000-8000-000000000001',now()+interval '4 hours',80,24000),
('20000000-0000-4000-8000-000000000004','00000000-0000-4000-8000-000000000003','10000000-0000-4000-8000-000000000003',now()+interval '5 hours',100,20000),
('20000000-0000-4000-8000-000000000005','00000000-0000-4000-8000-000000000004','10000000-0000-4000-8000-000000000002',now()+interval '7 hours',80,26000),
('20000000-0000-4000-8000-000000000006','00000000-0000-4000-8000-000000000005','10000000-0000-4000-8000-000000000003',now()+interval '9 hours',100,18000)
ON CONFLICT(id) DO NOTHING;
