-- Add 5,000 representative rows to exercise catalog plans and filter facet counts.
INSERT INTO movies(title,synopsis,poster_url,rating,release_date,duration_minutes,genres,languages)
SELECT 'Catalog Film ' || n, 'A representative catalogue synopsis for film ' || n,
       'https://placehold.co/500x750/222128/F6EEE8?text=Film+' || n,
       round((5 + random()*4.9)::numeric,1), current_date - (n % 365),
       80 + (n % 90),
       ARRAY[(ARRAY['Action','Adventure','Comedy','Drama','Family','Fantasy','Horror','Mystery','Romance','Sci-Fi','Thriller'])[1+(n%11)]],
       ARRAY[(ARRAY['English','Hindi','Kannada','Malayalam','Tamil','Telugu'])[1+(n%6)]]
FROM generate_series(1,5000) AS n;
