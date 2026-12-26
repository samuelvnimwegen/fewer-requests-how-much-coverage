package generations.multi_agent_chain;

import client.RestAssuredClient;
import io.restassured.http.ContentType;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;
import java.util.Map;

public class Usercreatewitharray extends RestAssuredClient {

    @Test
    public void createUserWithValidData() {
        String userJson = "[\n" +
                "  {\n" +
                "    \"id\": 1,\n" +
                "    \"username\": \"testuser1\",\n" +
                "    \"firstName\": \"Test\",\n" +
                "    \"lastName\": \"User\",\n" +
                "    \"email\": \"fixture13\u0040example.invalid\",\n" +
                "    \"password\": \"password123\",\n" +
                "    \"phone\": \"123-456-7890\",\n" +
                "    \"userStatus\": 1\n" +
                "  },\n" +
                "  {\n" +
                "    \"id\": 2,\n" +
                "    \"username\": \"testuser2\",\n" +
                "    \"firstName\": \"Test2\",\n" +
                "    \"lastName\": \"User2\",\n" +
                "    \"email\": \"fixture14\u0040example.invalid\",\n" +
                "    \"password\": \"password456\",\n" +
                "    \"phone\": \"098-765-4321\",\n" +
                "    \"userStatus\": 1\n" +
                "  }\n" +
                "]";
        Map<String, Object> headers = Map.of(
                "Content-Type", "application/json",
                "Accept", "application/json"
        );
        Response response = post("/user/createWithArray", null, headers, userJson);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void createUserWithMissingFields() {
        String userJson = "[\n" +
                "  {\n" +
                "    \"username\": \"testuser3\",\n" +
                "    \"email\": \"fixture15\u0040example.invalid\"\n" +
                "  }\n" +
                "]";
        Map<String, Object> headers = Map.of(
                "Content-Type", "application/json",
                "Accept", "application/json"
        );
        Response response = post("/user/createWithArray", null, headers, userJson);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void createUserWithInvalidEmail() {
        String userJson = "[\n" +
                "  {\n" +
                "    \"username\": \"testuser4\",\n" +
                "    \"firstName\": \"Test4\",\n" +
                "    \"lastName\": \"User4\",\n" +
                "    \"email\": \"invalid-email-format\",\n" +
                "    \"password\": \"password789\",\n" +
                "    \"phone\": \"123-123-1234\",\n" +
                "    \"userStatus\": 1\n" +
                "  }\n" +
                "]";
        Map<String, Object> headers = Map.of(
                "Content-Type", "application/json",
                "Accept", "application/json"
        );
        Response response = post("/user/createWithArray", null, headers, userJson);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void createUserWithXMLContentType() {
        String userXml = "<users>\n" +
                "  <user>\n" +
                "    <id>3</id>\n" +
                "    <username>testuser5</username>\n" +
                "    <firstName>Test5</firstName>\n" +
                "    <lastName>User5</lastName>\n" +
                "    <email>fixture16\u0040example.invalid</email>\n" +
                "    <password>password101</password>\n" +
                "    <phone>321-654-0987</phone>\n" +
                "    <userStatus>1</userStatus>\n" +
                "  </user>\n" +
                "</users>";
        Map<String, Object> headers = Map.of(
                "Content-Type", "application/xml",
                "Accept", "application/xml"
        );
        Response response = post("/user/createWithArray", null, headers, userXml);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void createUserWithUnsupportedContentType() {
        String userJson = "[\n" +
                "  {\n" +
                "    \"username\": \"testuser6\",\n" +
                "    \"firstName\": \"Test6\",\n" +
                "    \"lastName\": \"User6\",\n" +
                "    \"email\": \"fixture17\u0040example.invalid\",\n" +
                "    \"password\": \"password202\",\n" +
                "    \"phone\": \"456-789-0123\",\n" +
                "    \"userStatus\": 1\n" +
                "  }\n" +
                "]";
        Map<String, Object> headers = Map.of(
                "Content-Type", "text/plain",
                "Accept", "application/json"
        );
        Response response = post("/user/createWithArray", null, headers, userJson);
        Assert.assertEquals(response.getStatusCode(), 415);
    }

    @Test
    public void createUserWithEmptyArray() {
        String userJson = "[]";
        Map<String, Object> headers = Map.of(
                "Content-Type", "application/json",
                "Accept", "application/json"
        );
        Response response = post("/user/createWithArray", null, headers, userJson);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void createUserWithLargeArray() {
        StringBuilder userJson = new StringBuilder("[");
        for (int i = 7; i < 1000; i++) {
            userJson.append(String.format("{\n    \"id\": %d,\n    \"username\": \"testuser%d\",\n    \"firstName\": \"Test%d\",\n    \"lastName\": \"User%d\",\n    \"email\": \"testuser%fixture18\u0040example.invalid\",\n    \"password\": \"password%d\",\n    \"phone\": \"789-012-3456\",\n    \"userStatus\": 1\n},\n", i, i, i, i, i, i));
        }
        userJson.append("]");
        Map<String, Object> headers = Map.of(
                "Content-Type", "application/json",
                "Accept", "application/json"
        );
        Response response = post("/user/createWithArray", null, headers, userJson.toString());
        Assert.assertTrue(response.getStatusCode() == 200 || response.getStatusCode() == 413);
    }
}