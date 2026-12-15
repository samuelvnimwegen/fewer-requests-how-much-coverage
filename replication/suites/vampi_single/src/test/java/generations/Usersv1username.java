package generations;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.BeforeClass;
import org.testng.annotations.Test;

public class Usersv1username extends RestAssuredClient {

    @BeforeClass
    public void setupDatabase() {
        Response response = get("/createdb", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void getUserByUsername_HappyPath() {
        Response response = get("/users/v1/name1", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertNotNull(response.jsonPath().getString("username"));
        Assert.assertNotNull(response.jsonPath().getString("email"));
    }

    @Test
    public void getUserByUsername_UserNotFound() {
        Response response = get("/users/v1/nonexistentuser", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 404);
        Assert.assertEquals(response.jsonPath().getString("status"), "fail");
        Assert.assertEquals(response.jsonPath().getString("message"), "User not found");
    }

    @Test
    public void getUserByUsername_EmptyUsername() {
        Response response = get("/users/v1/", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 404);
    }

    @Test
    public void getUserByUsername_SpecialCharacters() {
        Response response = get("/users/v1/!@#$%^&*()", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 404);
    }

    @Test
    public void getUserByUsername_NumericUsername() {
        Response response = get("/users/v1/12345", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 404);
    }

    @Test
    public void getUserByUsername_WhitespaceUsername() {
        Response response = get("/users/v1/ ", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 404);
    }

    @Test
    public void deleteUserByUsername_HappyPath() {
        Response response = delete("/users/v1/name1", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertEquals(response.jsonPath().getString("status"), "success");
        Assert.assertEquals(response.jsonPath().getString("message"), "User deleted.");
    }

    @Test
    public void deleteUserByUsername_UserNotFound() {
        Response response = delete("/users/v1/nonexistentuser", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 404);
        Assert.assertEquals(response.jsonPath().getString("status"), "fail");
        Assert.assertEquals(response.jsonPath().getString("message"), "User not found!");
    }

    @Test
    public void deleteUserByUsername_NotAuthorized() {
        Response response = delete("/users/v1/name1", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 401);
        Assert.assertEquals(response.jsonPath().getString("status"), "fail");
        Assert.assertEquals(response.jsonPath().getString("message"), "Only Admins may delete users!");
    }
}