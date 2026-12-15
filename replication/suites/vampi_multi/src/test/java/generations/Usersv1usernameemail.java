package generations;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.BeforeClass;
import org.testng.annotations.Test;

import java.util.HashMap;
import java.util.Map;

public class Usersv1usernameemail extends RestAssuredClient {

    @BeforeClass
    public void setupDatabase() {
        Response response = get("/createdb", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void updateUserEmailSuccess() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Content-Type", "application/json");
        Response response = put("/users/v1/name1/email", null, headers, "{ \"email\": \"fixture26\u0040example.invalid\" }");
        Assert.assertEquals(response.getStatusCode(), 204);
    }

    @Test
    public void updateUserEmailUnauthorized() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Authorization", "Bearer invalid_token");
        headers.put("Content-Type", "application/json");
        Response response = put("/users/v1/name1/email", null, headers, "{ \"email\": \"fixture26\u0040example.invalid\" }");
        Assert.assertEquals(response.getStatusCode(), 401);
    }

    @Test
    public void updateUserEmailMissingContentType() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Authorization", "Bearer valid_token");
        Response response = put("/users/v1/name1/email", null, headers, "{ \"email\": \"fixture26\u0040example.invalid\" }");
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void updateUserEmailInvalidFormat() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Authorization", "Bearer valid_token");
        headers.put("Content-Type", "application/json");
        Response response = put("/users/v1/name1/email", null, headers, "{ \"email\": \"invalid-email\" }");
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void updateUserEmailMissingEmailField() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Authorization", "Bearer valid_token");
        headers.put("Content-Type", "application/json");
        Response response = put("/users/v1/name1/email", null, headers, "{ }");
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void updateUserEmailDifferentValidEmail() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Authorization", "Bearer valid_token");
        headers.put("Content-Type", "application/json");
        Response response = put("/users/v1/name1/email", null, headers, "{ \"email\": \"fixture27\u0040example.invalid\" }");
        Assert.assertEquals(response.getStatusCode(), 204);
    }

    @Test
    public void updateUserEmailEmptyField() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Authorization", "Bearer valid_token");
        headers.put("Content-Type", "application/json");
        Response response = put("/users/v1/name1/email", null, headers, "{ \"email\": \"\" }");
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void updateUserEmailMissingAuthorization() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Content-Type", "application/json");
        Response response = put("/users/v1/name1/email", null, headers, "{ \"email\": \"fixture26\u0040example.invalid\" }");
        Assert.assertEquals(response.getStatusCode(), 401);
    }
}