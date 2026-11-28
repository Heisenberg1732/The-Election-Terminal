# Modern geopandas/fiona/pyproj/shapely ship manylinux wheels with GDAL/
# GEOS/PROJ already bundled in, so a plain pip install works on this base
# image without any apt-get GDAL setup -- confirmed via the actual Fly
# build log (see deploy notes); revisit with apt-get libgdal-dev etc. only
# if a future dependency bump breaks that.
FROM python:3.12-slim

WORKDIR /app

# constraints.txt pins every package (runtime and transitive) to the versions the tests ran against, so a rebuild installs the same set.
COPY requirements.txt constraints.txt ./
RUN pip install --no-cache-dir -r requirements.txt -c constraints.txt

COPY app/ app/
# app/ imports the builders and Wikipedia parsers in ingestion/ at module scope (the background refreshers), so the package has to be in the image
# or `import app.main` fails; its raw scrape inputs are kept out by .dockerignore.
COPY ingestion/ ingestion/
# Seed copy of the SQLite DB + Census boundary/place data this app was
# last running on locally -- copied into the actual DATA_DIR (a mounted,
# persistent volume at /app/data) by entrypoint.sh on first boot only, so
# a redeploy never clobbers live data written after that. See
# entrypoint.sh's own comment for why this can't just live at /app/data
# directly in the image.
COPY data/ data_seed/
COPY entrypoint.sh .
RUN chmod +x entrypoint.sh

EXPOSE 8080
ENTRYPOINT ["./entrypoint.sh"]
