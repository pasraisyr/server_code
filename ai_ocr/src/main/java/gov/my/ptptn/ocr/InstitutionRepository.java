package gov.my.ptptn.ocr;

import gov.my.ptptn.db.aop.UseDatabase;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

/** itabung: names behind the institution and course codes. Empty when a code is unknown. */
@Repository
@UseDatabase("ELMASI")
public class InstitutionRepository {
    private final JdbcTemplate jdbc;

    public InstitutionRepository(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    public String institution(String code) {
        return first("SELECT lo05instdesc FROM cloinst WHERE lo05instcode = ?", code);
    }

    public String course(String institutionCode, String courseCode) {
        return first("SELECT lo34coursedesc FROM clocourse WHERE lo34inst = ? AND lo34coursecode = ?",
                institutionCode, courseCode);
    }

    private String first(String sql, Object... args) {
        return jdbc.query(sql, (rs, n) -> rs.getString(1), args).stream()
                .filter(s -> s != null).map(String::strip).findFirst().orElse("");
    }
}
