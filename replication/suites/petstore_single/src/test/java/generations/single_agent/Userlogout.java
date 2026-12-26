package generations.single_agent;

import client.RestAssuredClient;
import io.restassured.http.ContentType;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;

import java.util.Map;

public class Userlogout extends RestAssuredClient {

    @Test
    public void testLogoutUserSuccess() {
        // Test the successful logout operation
        Response response = get("/user/logout", null, null);
        Assert.assertEquals(response.getStatusCode(), 200, "Expected status code 200 for successful logout.");
        Assert.assertTrue(response.getContentType().contains(ContentType.JSON.toString()) || 
                          response.getContentType().contains(ContentType.XML.toString()), 
                          "Expected response content type to be JSON or XML.");
    }

    @Test
    public void testLogoutUserWithoutSession() {
        // Test logout operation when no user is logged in
        // Assuming the system should handle this gracefully
        Response response = get("/user/logout", null, null);
        Assert.assertEquals(response.getStatusCode(), 200, "Expected status code 200 even if no user is logged in.");
    }

    @Test
    public void testLogoutUserWithInvalidMethod() {
        // Test using an invalid HTTP method (POST) for logout
        Response response = post("/user/logout", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 405, "Expected status code 405 for method not allowed.");
    }

    @Test
    public void testLogoutUserWithHeaders() {
        // Test logout operation with additional headers
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = get("/user/logout", null, headers);
        Assert.assertEquals(response.getStatusCode(), 200, "Expected status code 200 for successful logout with headers.");
        Assert.assertTrue(response.getContentType().contains(ContentType.JSON.toString()), 
                          "Expected response content type to be JSON.");
    }

    @Test
    public void testLogoutUserWithInvalidHeaders() {
        // Test logout operation with invalid headers
        Map<String, Object> headers = Map.of("Authorization", "InvalidToken");
        Response response = get("/user/logout", null, headers);
        Assert.assertEquals(response.getStatusCode(), 200, "Expected status code 200 even with invalid headers.");
    }

    @Test
    public void testLogoutUserResponseContentTypeJson() {
        // Test logout operation with JSON response content type
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = get("/user/logout", null, headers);
        Assert.assertEquals(response.getStatusCode(), 200, "Expected status code 200 for successful logout.");
        Assert.assertTrue(response.getContentType().contains(ContentType.JSON.toString()), 
                          "Expected response content type to be JSON.");
    }

    @Test
    public void testLogoutUserResponseContentTypeXml() {
        // Test logout operation with XML response content type
        Map<String, Object> headers = Map.of("Accept", "application/xml");
        Response response = get("/user/logout", null, headers);
        Assert.assertEquals(response.getStatusCode(), 200, "Expected status code 200 for successful logout.");
        Assert.assertTrue(response.getContentType().contains(ContentType.XML.toString()), 
                          "Expected response content type to be XML.");
    }
}