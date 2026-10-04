# Build from the coalfield-platform directory, not from api/:
#
#   docker build -f api/Dockerfile .          (docker-compose.yml does this)
#
# WHY THE CONTEXT IS THE PARENT. The API is not self-contained in api/. It
# imports seven sibling modules from api/, imports data/watch.py, and reads
# JSON and panoramas from data/ through paths built as <api>/../data. This
# image used to be built from api/ and copied only main.py and
# prospectivity.py, so it could not have started: the first `import
# extraction` raised ModuleNotFoundError. Nothing noticed, because CI runs the
# API straight from a checkout, where the whole tree is present.
#
# So the image reproduces the repository layout -- /app/api beside /app/data --
# instead of rewriting paths for the container. The code resolves the same
# way in a checkout, in CI and here, and data/check_dockerfile.py verifies the
# image contents against what main.py actually imports and reads.

FROM python:3.12-slim

# Run as a non-root user. Trivially cheap here, and the first thing any
# container security scan will flag if it is missing.
RUN useradd --create-home --uid 10001 appuser

WORKDIR /app

COPY api/requirements.txt api/requirements.txt
RUN pip install --no-cache-dir -r api/requirements.txt

# Every module in api/, not a hand-kept list. A hand-kept list is exactly what
# fell out of date the first time a module was added.
COPY api/*.py api/

# What the API reads from data/ at runtime. Small, tracked files only. The
# drone rasters in data/imagery are hundreds of megabytes and gitignored, so
# they are mounted by docker-compose.yml rather than baked into the image.
COPY data/watch.py data/watch_state.json data/real_change.json \
     data/real_sites.json data/terrain_relief.json \
     data/imported_boundaries.json data/calibration.json \
     data/calibration_sar.json data/
COPY data/panoramas/ data/panoramas/
COPY data/imagery/manifest.json data/imagery/

# watch.py writes watch_state.json when a catalogue poll runs, so the
# non-root user has to own data/.
RUN chown -R appuser:appuser /app/data

# The document store's mount point, created here and owned by appuser so the
# named volume inherits that ownership the first time it is mounted. Docker
# seeds an empty named volume from the image's directory, permissions
# included; without this the directory arrives owned by root, the service
# drops to appuser, and every upload fails with EACCES at the moment it tries
# to write -- after validation, scoping and text extraction have all passed.
RUN mkdir -p /app/objects && chown appuser:appuser /app/objects

USER appuser
WORKDIR /app/api
EXPOSE 8000
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
