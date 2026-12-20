FROM public.ecr.aws/docker/library/python:3.11-slim
RUN pip install --no-cache-dir jupyterlab==4.4.10 'cupy-cuda12x[ctk]==13.6.0' nvidia-cuda-runtime-cu12 nvidia-cuda-nvrtc-cu12 nvidia-cublas-cu12
ENV LD_LIBRARY_PATH=/usr/local/lib/python3.11/site-packages/nvidia/cuda_nvrtc/lib:/usr/local/lib/python3.11/site-packages/nvidia/cuda_runtime/lib:/usr/local/lib/python3.11/site-packages/nvidia/cublas/lib:/usr/lib/wsl/lib:/usr/local/nvidia/lib64
ENV NVIDIA_DRIVER_CAPABILITIES=compute,utility HOME=/tmp/home JUPYTER_RUNTIME_DIR=/tmp/jupyter-runtime
RUN useradd --uid 10001 --create-home notebook && mkdir /workspace && chown notebook /workspace
WORKDIR /workspace
USER 10001:10001
