FROM justb4/jmeter:5.5

# Install Python 3 and pip
USER root
RUN apk add --no-cache python3 py3-pip

# Copy Python requirements and install dependencies
COPY python/requirements.txt /workspace/python/
RUN pip3 install --no-cache-dir -r /workspace/python/requirements.txt

# Copy Python script
COPY python/s3-event-fetcher.py /workspace/python/
RUN chmod +x /workspace/python/s3-event-fetcher.py

# Copy JMeter files (your existing setup)
COPY jmeter/ /workspace/jmeter/

# Set a neutral working directory; Jenkins will override this to the workspace when using docker.inside
WORKDIR /workspace