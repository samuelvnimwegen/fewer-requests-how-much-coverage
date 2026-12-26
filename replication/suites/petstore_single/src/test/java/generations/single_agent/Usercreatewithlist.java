package generations.single_agent;

import client.RestAssuredClient;
import io.restassured.http.ContentType;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;

import java.util.List;
import java.util.Map;

public class Usercreatewithlist extends RestAssuredClient {

    @Test
    public void createUserWithValidList() {
        // Test with a valid list of users
        String requestBody = "[{\"id\": 1, \"username\": \"user1\", \"firstName\": \"FixtureGivenOne\", \"lastName\": \"FixtureFamilyOne\", \"email\": \"fixture9\u0040example.invalid\", \"password\": \"password1\", \"phone\": \"1234567890\", \"userStatus\": 1},"
                           + "{\"id\": 2, \"username\": \"user2\", \"firstName\": \"FixtureGivenTwo\", \"lastName\": \"FixtureFamilyOne\", \"email\": \"fixture10\u0040example.invalid\", \"password\": \"password2\", \"phone\": \"0987654321\", \"userStatus\": 2}]";
        Map<String, Object> headers = Map.of("Content-Type", ContentType.JSON);
        Response response = post("/user/createWithList", null, headers, requestBody);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void createUserWithEmptyList() {
        // Test with an empty list
        String requestBody = "[]";
        Map<String, Object> headers = Map.of("Content-Type", ContentType.JSON);
        Response response = post("/user/createWithList", null, headers, requestBody);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void createUserWithInvalidContentType() {
        // Test with invalid content type
        String requestBody = "[{\"id\": 1, \"username\": \"user1\", \"firstName\": \"FixtureGivenOne\", \"lastName\": \"FixtureFamilyOne\", \"email\": \"fixture9\u0040example.invalid\", \"password\": \"password1\", \"phone\": \"1234567890\", \"userStatus\": 1}]";
        Map<String, Object> headers = Map.of("Content-Type", ContentType.XML);
        Response response = post("/user/createWithList", null, headers, requestBody);
        Assert.assertNotEquals(response.getStatusCode(), 200);
    }

    @Test
    public void createUserWithMalformedJson() {
        // Test with malformed JSON
        String requestBody = "[{\"id\": 1, \"username\": \"user1\", \"firstName\": \"FixtureGivenOne\", \"lastName\": \"FixtureFamilyOne\", \"email\": \"fixture9\u0040example.invalid\", \"password\": \"password1\", \"phone\": \"1234567890\", \"userStatus\": 1";
        Map<String, Object> headers = Map.of("Content-Type", ContentType.JSON);
        Response response = post("/user/createWithList", null, headers, requestBody);
        Assert.assertNotEquals(response.getStatusCode(), 200);
    }

    @Test
    public void createUserWithNullBody() {
        // Test with null body
        Map<String, Object> headers = Map.of("Content-Type", ContentType.JSON);
        Response response = post("/user/createWithList", null, headers, null);
        Assert.assertNotEquals(response.getStatusCode(), 200);
    }

    @Test
    public void createUserWithLargeList() {
        // Test with a large list of users
        StringBuilder requestBody = new StringBuilder("[");
        for (int i = 0; i < 1000; i++) {
            requestBody.append("{\"id\": ").append(i).append(", \"username\": \"user").append(i).append("\", \"firstName\": \"First").append(i).append("\", \"lastName\": \"Last").append(i).append("\", \"email\": \"user").append(i).append("@example.invalid\", \"password\": \"password").append(i).append("\", \"phone\": \"1234567890\", \"userStatus\": 1}");
            if (i < 999) {
                requestBody.append(",");
            }
        }
        requestBody.append("]");
        Map<String, Object> headers = Map.of("Content-Type", ContentType.JSON);
        Response response = post("/user/createWithList", null, headers, requestBody.toString());
        Assert.assertEquals(response.getStatusCode(), 200);
    }
}