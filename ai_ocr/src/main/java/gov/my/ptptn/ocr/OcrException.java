package gov.my.ptptn.ocr;

import org.springframework.http.HttpStatus;

/** A failure whose message is safe to return to the caller. */
public class OcrException extends RuntimeException {
    final HttpStatus status;

    public OcrException(HttpStatus status, String message) {
        this(status, message, null);
    }

    public OcrException(HttpStatus status, String message, Throwable cause) {
        super(message, cause);
        this.status = status;
    }
}
