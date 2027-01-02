FROM apify/actor-python:3.12
RUN useradd --create-home appuser
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY . ./
# Licenses of wrapped open-source projects ship inside the image.
RUN test -d THIRD_PARTY_NOTICES && ls THIRD_PARTY_NOTICES
USER appuser
CMD ["python3", "-m", "src"]
