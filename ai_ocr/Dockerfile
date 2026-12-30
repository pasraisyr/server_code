FROM eclipse-temurin:17-jre-alpine
# pdftotext and pdftoppm; the fonts are for letters that do not embed their own
RUN apk add --no-cache poppler-utils ttf-liberation
WORKDIR /app
COPY target/ocr-*.jar app.jar
ENTRYPOINT ["/bin/sh", "-c", "set -a; [ -f /opt/myptv2.0/common/config/ptptn.env ] && . /opt/myptv2.0/common/config/ptptn.env; set +a; exec java -jar /app/app.jar"]
