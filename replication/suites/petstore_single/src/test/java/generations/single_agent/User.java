package generations.single_agent;

import client.RestAssuredClient;
import io.restassured.http.ContentType;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;

import java.util.Map;

public class User extends RestAssuredClient {

    @Test
    public void createUserWithValidData() {
        String userJson = """
            {
                "id": 1,
                "username": "johndoe",
                "firstName": "FixtureGivenOne",
                "lastName": "FixtureFamilyOne",
                "email": "fixture1\u0040example.invalid",
                "password": "password123",
                "phone": "1234567890",
                "userStatus": 1
            }
        """;
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        Response response = post("/user", null, headers, userJson);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void createUserWithMissingFields() {
        String userJson = """
            {
                "username": "janedoe",
                "email": "fixture2\u0040example.invalid"
            }
        """;
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        Response response = post("/user", null, headers, userJson);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void createUserWithInvalidEmail() {
        String userJson = """
            {
                "id": 2,
                "username": "invalidemail",
                "firstName": "Invalid",
                "lastName": "Email",
                "email": "not-an-email",
                "password": "password123",
                "phone": "0987654321",
                "userStatus": 1
            }
        """;
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        Response response = post("/user", null, headers, userJson);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void createUserWithXMLContentType() {
        String userXml = """
            <User>
                <id>3</id>
                <username>xmluser</username>
                <firstName>XML</firstName>
                <lastName>User</lastName>
                <email>fixture3\u0040example.invalid</email>
                <password>password123</password>
                <phone>1122334455</phone>
                <userStatus>1</userStatus>
            </User>
        """;
        Map<String, Object> headers = Map.of("Content-Type", "application/xml");
        Response response = post("/user", null, headers, userXml);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void createUserWithEmptyPayload() {
        String emptyJson = "{}";
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        Response response = post("/user", null, headers, emptyJson);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void createUserWithUnsupportedContentType() {
        String userJson = """
            {
                "id": 4,
                "username": "unsupported",
                "firstName": "Unsupported",
                "lastName": "ContentType",
                "email": "fixture4\u0040example.invalid",
                "password": "password123",
                "phone": "6677889900",
                "userStatus": 1
            }
        """;
        Map<String, Object> headers = Map.of("Content-Type", "text/plain");
        Response response = post("/user", null, headers, userJson);
        Assert.assertNotEquals(response.getStatusCode(), 200);
    }
}