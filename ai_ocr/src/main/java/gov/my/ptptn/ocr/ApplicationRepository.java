package gov.my.ptptn.ocr;

import gov.my.ptptn.db.aop.UseDatabase;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

import java.util.Optional;

/** ionline: the application, its course and the applicant's name. */
@Repository
@UseDatabase("IONLINE")
public class ApplicationRepository {

    public record Application(String ic, String name, String institutionCode, String programme, String courseCode,
                              String courseType, String level, String duration, String startDate, String letterPath) {
    }

    private final JdbcTemplate jdbc;

    public ApplicationRepository(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    public Optional<Application> find(long applicationId) {
        return jdbc.query("SELECT a.la01nic, p.la01name, c.la01inst, c.la01program, c.la01coursecode, "
                        + "c.la01coursetype, c.la01edulvl, c.la01eduperiod, c.la01startdate, c.la01offerletterpath "
                        + "FROM cloapplication a "
                        + "JOIN clocoursedetails c ON c.id = a.clocoursedetails_instance_id "
                        + "LEFT JOIN clopersonal p ON p.id = a.clopersonal_instance_id WHERE a.id = ?",
                (rs, n) -> {
                    String[] v = new String[10];
                    for (int i = 0; i < v.length; i++) {
                        String s = rs.getString(i + 1);
                        v[i] = s == null ? "" : s.strip();
                    }
                    return new Application(v[0], v[1], v[2], v[3], v[4], v[5], v[6], v[7], v[8], v[9]);
                }, applicationId).stream().findFirst();
    }
}
