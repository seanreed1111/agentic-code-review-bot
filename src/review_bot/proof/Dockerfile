# The container that runs a generated test, and before that installs the reviewed project.
#
# The bot builds it the first time it needs it, and again when this file changes. It is built
# without any files from this machine. Both pins are checked by hash, on x86-64 and on Arm.
FROM python:3.13-slim@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f

# uv 0.14.0 from PyPI: the wheels for 64-bit Linux on Intel or AMD, and on Arm.
RUN printf '%s\n' \
      'uv==0.14.0 \' \
      '  --hash=sha256:db600d1278ae358b79cad74f956e1e147a9d234303dbf67c2749bb9f0446bb66 \' \
      '  --hash=sha256:8e0f49f43a6b8dffa1101e53543e751f8ef2b89e2554b820dfd556bc4a4ae3c3 \' \
      '  --hash=sha256:48006965143d897c13ea391911db5611305bddbfb87cd3703ee5ffe72515a471' \
      > /tmp/uv.txt \
    && pip install --no-cache-dir --no-deps --only-binary :all: --require-hashes -r /tmp/uv.txt \
    && rm /tmp/uv.txt

# A second lock: the bot also names a user that isn't root each time.
USER nobody
