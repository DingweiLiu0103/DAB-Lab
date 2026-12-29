# Supply the same CPython ABI as the standalone CPU trainer.
FROM mambaorg/micromamba:2.5.0@sha256:313021a575cb995a45357e26c48e7979cae278267c28e12c2ecac49c35729c8b AS conda
USER root
RUN micromamba create -y -p /opt/envs/conda -c conda-forge --override-channels python=3.12.16 pip=25.3 "setuptools<82"
FROM dataforge-trainer-tests:cpu
USER root
COPY --from=conda /opt/envs/conda /opt/envs/conda
RUN install -d -m 0700 -o 10001 -g 10001 /releases && echo '/usr/local/lib/python3.12/site-packages' > /opt/envs/conda/lib/python3.12/site-packages/dab_trainer.pth
USER 10001:10001
