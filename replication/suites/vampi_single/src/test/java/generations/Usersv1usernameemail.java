package generations;
import java.util.Map;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.BeforeClass;
import org.testng.annotations.Test;

public class Usersv1usernameemail extends RestAssuredClient {

    private final String validUsername = "testuser";
    private final String validEmail = "fixture5\u0040example.invalid";
    private final String invalidEmail = "invalid-email";
    private final String emptyEmail = "";
    private final String unauthorizedToken = "invalid_token";

    @BeforeClass
    public void setupDatabase() {
        Response response = get("/createdb", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void updateEmailHappyPath() {
        String requestBody = "{\"email\": \"" + validEmail + "\"}";
        Response response = put("/users/v1/" + validUsername + "/email", null, null, requestBody);
        Assert.assertEquals(response.getStatusCode(), 204);
    }

    @Test
    public void updateEmailWithInvalidEmail() {
        String requestBody = "{\"email\": \"" + invalidEmail + "\"}";
        Response response = put("/users/v1/" + validUsername + "/email", null, null, requestBody);
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertTrue(response.getBody().asString().contains("Please Provide a valid email address."));
    }

    @Test
    public void updateEmailWithEmptyEmail() {
        String requestBody = "{\"email\": \"" + emptyEmail + "\"}";
        Response response = put("/users/v1/" + validUsername + "/email", null, null, requestBody);
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertTrue(response.getBody().asString().contains("Please Provide a valid email address."));
    }

    @Test
    public void updateEmailUnauthorized() {
        String requestBody = "{\"email\": \"" + validEmail + "\"}";
        Response response = put("/users/v1/" + validUsername + "/email", null, Map.of("Authorization", "Bearer " + unauthorizedToken), requestBody);
        Assert.assertEquals(response.getStatusCode(), 401);
        Assert.assertTrue(response.getBody().asString().contains("Invalid token. Please log in again."));
    }

    @Test
    public void updateEmailWithNonExistentUser() {
        String requestBody = "{\"email\": \"" + validEmail + "\"}";
        Response response = put("/users/v1/nonexistentuser/email", null, null, requestBody);
        Assert.assertEquals(response.getStatusCode(), 204); // Assuming the API does not return an error for non-existent users
    }

    @Test
    public void updateEmailWithSpecialCharacters() {
        String requestBody = "{\"email\": \"user!@example.invalid\"}";
        Response response = put("/users/v1/" + validUsername + "/email", null, null, requestBody);
        Assert.assertEquals(response.getStatusCode(), 204);
    }

    @Test
    public void updateEmailWithLongEmail() {
        String longEmail = "a".repeat(256) + "@example.invalid"; // Exceeding typical email length
        String requestBody = "{\"email\": \"" + longEmail + "\"}";
        Response response = put("/users/v1/" + validUsername + "/email", null, null, requestBody);
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertTrue(response.getBody().asString().contains("Please Provide a valid email address."));
    }
}