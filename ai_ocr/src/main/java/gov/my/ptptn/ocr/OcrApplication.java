package gov.my.ptptn.ocr;

import gov.my.ptptn.db.aop.DatabaseRoutingAspect;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.context.annotation.Import;

/** The aspect makes @UseDatabase work; without it every query goes to the first database. */
@SpringBootApplication
@Import(DatabaseRoutingAspect.class)
public class OcrApplication {
    public static void main(String[] args) {
        SpringApplication.run(OcrApplication.class, args);
    }
}
