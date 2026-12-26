package generations;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.BeforeClass;
import org.testng.annotations.Test;

public class Usersv1usernamepassword extends RestAssuredClient {

    @BeforeClass
    public void setupDatabase() {
        Response response = get("/createdb", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void updatePasswordHappyPath() {
        String username = "name1";
        String newPassword = "pass4";
        String requestBody = "{\"password\": \"" + newPassword + "\"}";
        Response response = put("/users/v1/" + username + "/password", null, null, requestBody);
        Assert.assertEquals(response.getStatusCode(), 204);
    }

    @Test
    public void updatePasswordInvalidUsername() {
        String username = "invalidUser";
        String newPassword = "pass4";
        String requestBody = "{\"password\": \"" + newPassword + "\"}";
        Response response = put("/users/v1/" + username + "/password", null, null, requestBody);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void updatePasswordMalformedData() {
        String username = "name1";
        String requestBody = "{\"pass\": \"pass4\"}"; // Malformed key
        Response response = put("/users/v1/" + username + "/password", null, null, requestBody);
        Assert.assertEquals(response.getStatusCode(), 400);
        Assert.assertEquals(response.jsonPath().getString("status"), "fail");
        Assert.assertEquals(response.jsonPath().getString("message"), "Malformed Data");
    }

    @Test
    public void updatePasswordUnauthorized() {
        String username = "name1";
        String newPassword = "pass4";
        String requestBody = "{\"password\": \"" + newPassword + "\"}";
        Response response = put("/users/v1/" + username + "/password", null, null, requestBody);
        Assert.assertEquals(response.getStatusCode(), 401);
        Assert.assertEquals(response.jsonPath().getString("status"), "fail");
        Assert.assertEquals(response.jsonPath().getString("message"), "Invalid token. Please log in again.");
    }

    @Test
    public void updatePasswordEmptyPassword() {
        String username = "name1";
        String requestBody = "{\"password\": \"\"}"; // Empty password
        Response response = put("/users/v1/" + username + "/password", null, null, requestBody);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void updatePasswordNullPassword() {
        String username = "name1";
        String requestBody = "{\"password\": null}"; // Null password
        Response response = put("/users/v1/" + username + "/password", null, null, requestBody);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void updatePasswordSpecialCharacters() {
        String username = "name1";
        String newPassword = "!@#$%^&*()_+";
        String requestBody = "{\"password\": \"" + newPassword + "\"}";
        Response response = put("/users/v1/" + username + "/password", null, null, requestBody);
        Assert.assertEquals(response.getStatusCode(), 204);
    }
}