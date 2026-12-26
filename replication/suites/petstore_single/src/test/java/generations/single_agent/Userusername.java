package generations.single_agent;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;

import java.util.Map;

public class Userusername extends RestAssuredClient {

    @Test
    public void getUserByValidUsername() {
        String username = "user1";
        Response response = get("/user/" + username, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertNotNull(response.getBody().jsonPath().getString("username"));
    }

    @Test
    public void getUserByNonExistentUsername() {
        String username = "nonexistentuser";
        Response response = get("/user/" + username, null, null);
        Assert.assertEquals(response.getStatusCode(), 404);
    }

    @Test
    public void getUserByInvalidUsername() {
        String username = "invalid@username!";
        Response response = get("/user/" + username, null, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void getUserByEmptyUsername() {
        String username = "";
        Response response = get("/user/" + username, null, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void updateUserWithValidData() {
        String username = "user1";
        String userData = "{\"id\": 1, \"username\": \"user1\", \"firstName\": \"FixtureGivenOne\", \"lastName\": \"FixtureFamilyOne\", \"email\": \"fixture9\u0040example.invalid\", \"password\": \"password\", \"phone\": \"1234567890\", \"userStatus\": 1}";
        Response response = put("/user/" + username, null, null, userData);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void updateUserWithMissingFields() {
        String username = "user1";
        String userData = "{\"id\": 1, \"username\": \"user1\"}";
        Response response = put("/user/" + username, null, null, userData);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void updateUserWithInvalidDataTypes() {
        String username = "user1";
        String userData = "{\"id\": \"invalid\", \"username\": \"user1\", \"firstName\": \"FixtureGivenOne\", \"lastName\": \"FixtureFamilyOne\", \"email\": \"fixture9\u0040example.invalid\", \"password\": \"password\", \"phone\": \"1234567890\", \"userStatus\": 1}";
        Response response = put("/user/" + username, null, null, userData);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void updateUserWithInvalidUsername() {
        String username = "invalid@username!";
        String userData = "{\"id\": 1, \"username\": \"user1\", \"firstName\": \"FixtureGivenOne\", \"lastName\": \"FixtureFamilyOne\", \"email\": \"fixture9\u0040example.invalid\", \"password\": \"password\", \"phone\": \"1234567890\", \"userStatus\": 1}";
        Response response = put("/user/" + username, null, null, userData);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void updateUserWithEmptyUsername() {
        String username = "";
        String userData = "{\"id\": 1, \"username\": \"user1\", \"firstName\": \"FixtureGivenOne\", \"lastName\": \"FixtureFamilyOne\", \"email\": \"fixture9\u0040example.invalid\", \"password\": \"password\", \"phone\": \"1234567890\", \"userStatus\": 1}";
        Response response = put("/user/" + username, null, null, userData);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void deleteUserByValidUsername() {
        String username = "user1";
        Response response = delete("/user/" + username, null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void deleteUserByNonExistentUsername() {
        String username = "nonexistentuser";
        Response response = delete("/user/" + username, null, null, null);
        Assert.assertEquals(response.getStatusCode(), 404);
    }

    @Test
    public void deleteUserByInvalidUsername() {
        String username = "invalid@username!";
        Response response = delete("/user/" + username, null, null, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void deleteUserByEmptyUsername() {
        String username = "";
        Response response = delete("/user/" + username, null, null, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }
}