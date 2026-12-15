package generations;

import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;

import client.RestAssuredClient;
import java.util.Map; // Importing Map class

import static config.RestfulBookerAPI.*;
import static io.restassured.RestAssured.given;

public class Ping extends RestAssuredClient {

    @Test
    public void testPingWithAcceptHeader() {
        Response response = get("/ping", null, Map.of("Accept", "application/json"));
        Assert.assertEquals(response.getStatusCode(), 201);
        Assert.assertTrue(response.getBody().asString() instanceof String);
    }

    @Test
    public void testPingWithoutAcceptHeader() {
        Response response = get("/ping", null, null);
        Assert.assertEquals(response.getStatusCode(), 201);
        Assert.assertTrue(response.getBody().asString() instanceof String);
    }

    @Test
    public void testPingWithUnsupportedAcceptHeader() {
        Response response = get("/ping", null, Map.of("Accept", "text/plain"));
        Assert.assertEquals(response.getStatusCode(), 201);
        Assert.assertTrue(response.getBody().asString() instanceof String);
    }

    @Test
    public void testPingWithMultipleAcceptHeaders() {
        Response response = get("/ping", null, Map.of("Accept", "application/json, text/html"));
        Assert.assertEquals(response.getStatusCode(), 201);
        Assert.assertTrue(response.getBody().asString() instanceof String);
    }

    @Test
    public void testPingWithPostMethod() {
        Response response = post("/ping", null, Map.of("Accept", "application/json"), null);
        Assert.assertEquals(response.getStatusCode(), 405);
    }

    @Test
    public void testPingWithMalformedAcceptHeader() {
        Response response = get("/ping", null, Map.of("Accept", "application/json,"));
        Assert.assertEquals(response.getStatusCode(), 201);
        Assert.assertTrue(response.getBody().asString() instanceof String);
    }

    @Test
    public void testPingWithInvalidAcceptHeader() {
        Response response = get("/ping", null, Map.of("Accept", "application/invalid"));
        Assert.assertEquals(response.getStatusCode(), 201);
        Assert.assertTrue(response.getBody().asString() instanceof String);
    }
}